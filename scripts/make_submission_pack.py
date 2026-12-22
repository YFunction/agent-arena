"""打一个盲审/提交用的干净源码包（Beta 版程序 + 源代码）。

为什么要单独打包，而不是让评委/队友直接 `git clone`：
  1. 仓库里混着大量开发期内部文档（HANDOFF、评审回复、对外评审记录、选题草稿、
     peer brief、threads、内部测试账号痕迹等），不能原样交出去；
  2. git 历史里有真实作者邮箱，违反盲审匿名纪律——包内不带 `.git`；
  3. 线上演示 IP 写在少量文档/示例里，盲审包里统一替换为 `127.0.0.1`；
  4. 仓库体积大（android/、tests/、node_modules 等），提交包只放可运行所需+说明。

白名单打包（列出要放的，而不是从全仓删）：
  - 根：preview.bat、requirements.txt、.env.example、README.md（取自 docs/提交包README.md）
  - src/arena/**、tasks/*.yaml、sdk/**、examples/**
  - web/：index.html、package.json、package-lock.json、tsconfig.json、vite.config.ts、
          README.md、public/**、src/**、dist/**（已构建产物）
  - scripts/：preview.py、lab.py、accounts.py、new_task.py、review_page.py
  - docs/：对外技术文档白名单（见 DOCS_KEEP）

用法：
    python scripts/make_submission_pack.py                 # 产出 dist/submission/agent-arena-beta-src-v1.zip
    python scripts/make_submission_pack.py --verify        # 打包后解压编译/导入冒烟
    python scripts/make_submission_pack.py --check         # 只复核已有 zip（禁区/敏感串/清单哈希）
    python scripts/make_submission_pack.py --out path.zip
"""

from __future__ import annotations

import argparse
import hashlib
import io
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACK_DIR = "agent-arena"
PACK_VERSION = "v1"
DEFAULT_OUT = ROOT / "dist" / "submission" / f"agent-arena-beta-src-{PACK_VERSION}.zip"
FIXED_TIME = (2026, 1, 1, 0, 0, 0)

# 只放对外可读的技术文档
DOCS_KEEP = (
    "agent-integration.md",
    "agent-guide.md",
    "data-model.md",
    "diagnosis-report-schema.md",
    "diagnosis-report.schema.json",
    "error-patterns-v0.yaml",
    "executor-semantics.md",
    "learner-appearance.md",
    "task-families.yaml",
    "skill-taxonomy-v0.yaml",
)

SCRIPTS_KEEP = (
    "preview.py",
    "lab.py",
    "accounts.py",
    "new_task.py",
    "review_page.py",
)

TEXT_SUFFIXES = {
    ".py", ".md", ".yaml", ".yml", ".json", ".txt", ".ts", ".tsx", ".css",
    ".html", ".js", ".bat", ".example", ".sh", ".svg",
}
SKIP_DIRS = {"__pycache__", "node_modules", ".pytest_cache", ".git", "previews"}
SKIP_FILES = {".DS_Store", "Thumbs.db"}

# 应被清掉的路径片段（check 时拦截）
FORBIDDEN_PATH_PARTS = (
    "/.git/", "/tests/", "/android/", "/node_modules/", "/__pycache__/",
    "/web/previews/", "/logs/", "/tmp-verify/", "/dist/pack/",
    "HANDOFF", "local.properties", "review-response",
    "BACKLOG", "项目计划书草稿", "contest-package", "redteam", "external-review",
    "peer-brief", "/threads/", "task-authoring-log", "parallel-authoring",
    "deployment-", "试用包",
)

# 文本中不许出现的串（匿名 / 本机 / 内部账号 / 线上 IP）
FORBIDDEN_TEXT = (
    "124.70.66.219",
    "董科宏",
    "kehong",
    "3310183233",
    "judge01",
    "DcHVrgascV",
    "18985",
)

REQUIRED = (
    "README.md",
    "preview.bat",
    "requirements.txt",
    ".env.example",
    "src/arena/submission_api.py",
    "src/arena/diagnosis_report.py",
    "web/dist/index.html",
    "tasks/dbg-001-order-report.yaml",
    "docs/agent-integration.md",
    "examples/agent_template.py",
    "sdk/arena_agent_client.py",
)


class PackError(RuntimeError):
    """打包条件不满足：消息直接给人看。"""


def _sanitize_text(text: str) -> str:
    text = text.replace("http://124.70.66.219:8091", "http://127.0.0.1:8091")
    text = text.replace("124.70.66.219", "127.0.0.1")
    return text


def _add(files: dict[str, bytes], rel: str, src: Path) -> None:
    rel = rel.replace("\\", "/").strip("/")
    if src.is_dir():
        for path in sorted(src.rglob("*")):
            if not path.is_file():
                continue
            if any(part in SKIP_DIRS for part in path.parts) or path.name in SKIP_FILES:
                continue
            sub = path.relative_to(src).as_posix()
            _add(files, f"{rel}/{sub}", path)
        return
    if not src.is_file():
        raise PackError(f"缺少打包源文件：{src}")
    data = src.read_bytes()
    if src.suffix.lower() in TEXT_SUFFIXES or src.name in (".env.example",):
        text = data.decode("utf-8")
        data = _sanitize_text(text).encode("utf-8")
    files[rel] = data


def collect() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    # 根
    for name in ("preview.bat", "requirements.txt", ".env.example"):
        _add(files, name, ROOT / name)
    readme = ROOT / "docs" / "提交包README.md"
    if not readme.is_file():
        raise PackError("缺少 docs/提交包README.md（包内 README.md 的来源）")
    _add(files, "README.md", readme)
    # 代码与资产
    _add(files, "src/arena", ROOT / "src" / "arena")
    _add(files, "tasks", ROOT / "tasks")
    _add(files, "sdk", ROOT / "sdk")
    _add(files, "examples", ROOT / "examples")
    # 脚本白名单
    for name in SCRIPTS_KEEP:
        _add(files, f"scripts/{name}", ROOT / "scripts" / name)
    # 文档白名单
    for name in DOCS_KEEP:
        _add(files, f"docs/{name}", ROOT / "docs" / name)
    # 前端：显式文件 + 目录
    for name in ("index.html", "package.json", "package-lock.json", "tsconfig.json",
                 "vite.config.ts", "README.md"):
        _add(files, f"web/{name}", ROOT / "web" / name)
    for sub in ("public", "src", "dist"):
        _add(files, f"web/{sub}", ROOT / "web" / sub)
    # 只收 .py / .yaml，避免把临时文件带进来
    files = {k: v for k, v in files.items() if not k.endswith((".pyc", ".pyo", ".db", ".sqlite3"))}
    return files


def _manifest(files: dict[str, bytes]) -> bytes:
    lines = []
    for rel in sorted(files):
        digest = hashlib.sha256(files[rel]).hexdigest()
        lines.append(f"{digest}  {rel}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def build(out: Path = DEFAULT_OUT) -> Path:
    files = collect()
    missing = [p for p in REQUIRED if p not in files]
    if missing:
        raise PackError(f"包内缺少必需文件：{missing}")
    manifest = _manifest(files)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in sorted(files):
            info = zipfile.ZipInfo(f"{PACK_DIR}/{rel}", date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, files[rel])
        info = zipfile.ZipInfo(f"{PACK_DIR}/MANIFEST.sha256", date_time=FIXED_TIME)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        zf.writestr(info, manifest)
    return out


def check(zip_path: Path) -> list[str]:
    """复核 zip：路径禁区、敏感串、必需文件、清单哈希。返回错误列表。"""
    errors: list[str] = []
    if not zip_path.is_file():
        return [f"找不到压缩包：{zip_path}"]
    with zipfile.ZipFile(zip_path) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        rels = {}
        for name in names:
            if not name.startswith(PACK_DIR + "/"):
                errors.append(f"顶层目录不对：{name}")
                continue
            rels[name[len(PACK_DIR) + 1:]] = name
        for rel, name in rels.items():
            low = "/" + rel.lower()
            for bad in FORBIDDEN_PATH_PARTS:
                if bad.lower() in low:
                    errors.append(f"禁入路径：{rel}（命中 {bad}）")
                    break
            if rel == ".env" or rel.endswith("/.env"):
                errors.append(f"禁入文件：{rel}")
            data = zf.read(name)
            if rel.endswith(".pyc") or rel.endswith(".db"):
                errors.append(f"禁入临时产物：{rel}")
            if rel == "MANIFEST.sha256":
                continue
            if rel.split(".")[-1].lower() in {s.lstrip(".") for s in TEXT_SUFFIXES} or rel.endswith(".env.example"):
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                for token in FORBIDDEN_TEXT:
                    if token in text:
                        errors.append(f"敏感串「{token}」出现在 {rel}")
        for req in REQUIRED:
            if req not in rels:
                errors.append(f"缺少必需文件：{req}")
        # 清单对账
        manifest_raw = zf.read(f"{PACK_DIR}/MANIFEST.sha256").decode("utf-8") if f"{PACK_DIR}/MANIFEST.sha256" in names else ""
        if not manifest_raw:
            errors.append("缺少 MANIFEST.sha256")
        else:
            listed = {}
            for line in manifest_raw.splitlines():
                if not line.strip():
                    continue
                digest, rel = line.split("  ", 1)
                listed[rel] = digest
            actual = {rel: hashlib.sha256(zf.read(name)).hexdigest()
                      for rel, name in rels.items() if rel != "MANIFEST.sha256"}
            if set(listed) != set(actual):
                only_listed = sorted(set(listed) - set(actual))[:5]
                only_actual = sorted(set(actual) - set(listed))[:5]
                errors.append(f"清单文件集合不一致：多列={only_listed}，漏列={only_actual}")
            for rel, digest in listed.items():
                if rel in actual and actual[rel] != digest:
                    errors.append(f"哈希不一致：{rel}")
        task_count = sum(1 for rel in rels if rel.startswith("tasks/") and rel.endswith(".yaml"))
        if task_count != 37:
            errors.append(f"任务数应为 37，实际 {task_count}")
    return errors


def _smoke(dir_path: Path) -> list[str]:
    errors: list[str] = []
    env_py = sys.executable
    code = (
        "import sys; sys.path.insert(0, 'src');"
        "import arena.submission_api, arena.diagnosis_report, arena.hosting, arena.agent_contract;"
        "print('import ok')"
    )
    r = subprocess.run([env_py, "-c", code], cwd=dir_path, capture_output=True, text=True)
    if r.returncode != 0:
        errors.append("导入冒烟失败：" + (r.stderr or r.stdout).strip()[-400:])
    r = subprocess.run([env_py, "scripts/preview.py", "--help"], cwd=dir_path,
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        errors.append("preview.py --help 失败：" + (r.stderr or r.stdout).strip()[-400:])
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="打盲审/提交用干净源码包")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="只复核已有 zip")
    parser.add_argument("--verify", action="store_true", help="打包后解压做导入/help 冒烟")
    args = parser.parse_args(argv)

    if args.check and not args.out.exists():
        print(f"找不到压缩包：{args.out}")
        return 2

    if not args.check:
        path = build(args.out)
        size = path.stat().st_size
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if not n.endswith("/")]
            raw = sum(i.file_size for i in zf.infolist())
        print(f"已生成：{path}")
        print(f"文件数：{len(names)} · 压缩后 {size / 1024 / 1024:.2f} MB（原始 {raw / 1024 / 1024:.2f} MB）")
        print(f"sha256：{hashlib.sha256(path.read_bytes()).hexdigest()}")

    errors = check(args.out)
    if errors:
        print("复核失败：")
        for e in errors:
            print("  -", e)
        return 1
    print("复核通过：无禁入路径、无敏感串、必需文件齐全、清单哈希一致")

    if args.verify:
        with tempfile.TemporaryDirectory(prefix="arena-pack-verify-") as tmp:
            with zipfile.ZipFile(args.out) as zf:
                zf.extractall(tmp)
            smoke_errors = _smoke(Path(tmp) / PACK_DIR)
        if smoke_errors:
            print("冒烟失败：")
            for e in smoke_errors:
                print("  -", e)
            return 1
        print("冒烟通过：模块可导入、preview.py --help 正常")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
