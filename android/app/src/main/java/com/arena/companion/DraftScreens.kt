package com.arena.companion

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.roundToInt

/**
 * 新功能的离线 UI 初稿。只展示确实存在的本地报告、训练单和提醒数据；
 * 领取提示、迁移题与管理端统计必须等待带凭证的接口响应，不在 APK 里伪造。
 */
@Composable
fun DashboardScreen(
    modifier: Modifier = Modifier,
    report: Report?,
    plan: TrainingPlan?,
    reminder: Reminder?,
    onReport: () -> Unit,
    onTraining: () -> Unit,
    onReview: () -> Unit,
    onEvidence: () -> Unit,
    onJourney: () -> Unit,
) {
    DraftPage(modifier) {
        item {
            Column {
                DraftWordmark()
                Spacer(Modifier.height(26.dp))
                Text("每次尝试，\n都算数。", style = TDisplay, lineHeight = 48.sp)
                Spacer(Modifier.height(12.dp))
                Text("从诊断到下一次练习，让进步有据可循。", style = TBody, color = Ink2)
                Spacer(Modifier.height(14.dp))
                Tag("离线样例", Brand)
            }
        }

        item {
            SurfaceCard(hero = true, padding = PaddingValues(22.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text("最近一次评测", style = TEyebrow, color = Brand)
                    Text("查看报告  ↗", color = Brand, fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.clickable(onClick = onReport))
                }
                Spacer(Modifier.height(18.dp))
                if (report == null) {
                    Text("还没有可展示的报告", style = TH2)
                } else {
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text("${(report.ratio * 100).roundToInt()}", fontSize = 72.sp,
                            fontWeight = FontWeight.SemiBold, color = Ink,
                            letterSpacing = (-4).sp, lineHeight = 74.sp)
                        Text("%", fontSize = 29.sp, fontWeight = FontWeight.Medium,
                            color = Ink2, modifier = Modifier.padding(start = 3.dp, bottom = 10.dp))
                        Spacer(Modifier.weight(1f))
                        Box(Modifier.size(46.dp).clip(ContinuousCornerShape(16.dp))
                            .background(Brand.copy(alpha = 0.1f)), contentAlignment = Alignment.Center) {
                            Text("↗", fontSize = 25.sp, color = Brand)
                        }
                    }
                    Spacer(Modifier.height(10.dp))
                    Text("有效得分 ${fmt(report.awarded)} / 权重 ${fmt(report.totalWeight)}",
                        style = TSmall)
                    Spacer(Modifier.height(18.dp))
                    HorizontalDivider(color = Line)
                    Spacer(Modifier.height(14.dp))
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        MiniStat("通过", report.byState.find { it.first == "pass" }?.second?.toString() ?: "0", Pass)
                        MiniStat("待修复", report.byState.find { it.first == "fail" }?.second?.toString() ?: "0", Fail)
                        MiniStat("技能缺口", report.gaps.size.toString(), Brand)
                    }
                }
            }
        }

        item { DraftSection("接下来", "一眼看清今天") }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                CompactAction(
                    modifier = Modifier.weight(1f),
                    eyebrow = "继续练习",
                    title = plan?.next?.let { "第 ${it.difficulty} 档" } ?: "训练单",
                    detail = plan?.next?.title ?: "查看当前训练路径",
                    tint = Brand,
                    onClick = onTraining,
                )
                CompactAction(
                    modifier = Modifier.weight(1f),
                    eyebrow = "今日复习",
                    title = reminder?.rows?.size?.let { "$it 项" } ?: "清单",
                    detail = reminder?.headline ?: "查看到期安排",
                    tint = Pass,
                    onClick = onReview,
                )
            }
        }

        item { DraftSection("理解这次结果", "从结论走向证据") }
        item {
            SurfaceCard {
                Text("哪一步出了问题？", style = TH2)
                Spacer(Modifier.height(6.dp))
                Text("沿着断言与工具调用查看依据，再决定下一步怎么练。", style = TSmall)
                Spacer(Modifier.height(16.dp))
                DraftButton("打开证据地图", onEvidence)
            }
        }
        item {
            if (report?.gaps.isNullOrEmpty()) {
                DraftHint("本次没有可展示的技能缺口。")
            } else {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    report!!.gaps.take(2).forEach { gap ->
                        Row(Modifier.fillMaxWidth().clip(InnerShape).background(CardBg)
                            .padding(horizontal = 15.dp, vertical = 13.dp),
                            verticalAlignment = Alignment.CenterVertically) {
                            Box(Modifier.size(7.dp).clip(PillShape).background(Fail))
                            Spacer(Modifier.width(10.dp))
                            Text(gap.skillLabel, style = TBody, modifier = Modifier.weight(1f))
                            Text("待巩固", style = TMicro, color = Fail)
                        }
                    }
                }
            }
        }
        item {
            Text("探索完整练习路径  →", color = Brand, fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.fillMaxWidth().clickable(onClick = onJourney)
                    .padding(vertical = 13.dp))
        }
    }
}

@Composable
fun JourneyScreen(
    modifier: Modifier = Modifier,
    plan: TrainingPlan?,
    reminder: Reminder?,
    onEvidence: () -> Unit,
    onHints: () -> Unit,
    onTraining: () -> Unit,
    onTransfer: () -> Unit,
    onReview: () -> Unit,
    onQuality: () -> Unit,
) {
    DraftPage(modifier) {
        item { DraftHeader("LEARNING PATH", "练习路径", "看见问题，练习，再用陌生题验证。") }
        item {
            SurfaceCard(hero = true) {
                Text("当前阶段", style = TEyebrow, color = Brand)
                Spacer(Modifier.height(8.dp))
                Text(
                    plan?.level?.let { "第 $it 档 / 共 ${plan.levelsTotal} 档" } ?: "从最近一次诊断出发",
                    style = TH1,
                )
                Spacer(Modifier.height(8.dp))
                Text(plan?.next?.title ?: "先查看报告，再选择下一步。", style = TSmall)
            }
        }
        item { DraftSection("学习闭环", "四步，环环有据") }
        item {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                JourneyStep("01", "看证据", "沿着判据回看这次调用", Brand, onEvidence)
                JourneyStep("02", "取提示", "卡住时逐级领取作者提示", Warn, onHints)
                JourneyStep("03", "练下一档", plan?.next?.title ?: "查看训练单", Pass, onTraining)
                JourneyStep("04", "验迁移", "用没做过的变体验证掌握", Ink2, onTransfer)
            }
        }
        item { DraftSection("按时回看", "服务端决定今日清单") }
        item {
            SurfaceCard {
                Text(reminder?.headline ?: "今日复习", style = TH2)
                Spacer(Modifier.height(6.dp))
                Text(reminder?.notice ?: "复习任务将在到期时出现在这里。", style = TSmall)
                Spacer(Modifier.height(14.dp))
                DraftOutlineButton("查看复习清单", onReview)
            }
        }
        item {
            Text("作者工作台预览  ↗", style = TSmall, color = Ink3,
                modifier = Modifier.fillMaxWidth().clickable(onClick = onQuality)
                    .padding(vertical = 12.dp))
        }
    }
}

@Composable
fun EvidenceDraftScreen(
    modifier: Modifier = Modifier,
    report: Report?,
    onBack: () -> Unit,
) {
    DraftPage(modifier) {
        item { BackRow("返回", onBack) }
        item { DraftHeader("EVIDENCE MAP", "证据地图", "逐条回看判据与已有观察。") }
        item {
            SurfaceCard(hero = true) {
                Text("本次判据", style = TEyebrow, color = Brand)
                Spacer(Modifier.height(8.dp))
                Text(report?.assertions?.size?.let { "$it 条" } ?: "无数据", style = TDisplay)
                Spacer(Modifier.height(5.dp))
                Text("通过、未通过、没跑完与证据不足分开呈现。", style = TSmall)
            }
        }
        item { DraftSection("判据与观察", "来自这份报告") }
        if (report == null) {
            item { DraftHint("没有可展示的报告。") }
        } else {
            items(report.assertions) { assertion ->
                SurfaceCard {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(9.dp).clip(PillShape).then(
                            if (assertion.state == "unscored") Modifier.border(1.dp, draftStateColor(assertion.state), PillShape)
                            else Modifier.background(draftStateColor(assertion.state))
                        ))
                        Spacer(Modifier.width(10.dp))
                        Text(assertion.title, style = TH2, modifier = Modifier.weight(1f))
                        Text(stateLabel(assertion.state), style = TSmall,
                            color = draftStateColor(assertion.state))
                    }
                    val detail = assertion.notes.firstOrNull()?.text ?: assertion.note
                    if (assertion.state != "unscored" && !detail.isNullOrBlank()) {
                        Spacer(Modifier.height(11.dp))
                        Text(detail, style = TSmall)
                    }
                    if (assertion.state != "unscored" && assertion.diffs.isNotEmpty()) {
                        Spacer(Modifier.height(12.dp))
                        assertion.diffs.forEach { diff ->
                            Text("${diff.field}  ·  期望 ${diff.expected}  /  实际 ${diff.actual}",
                                style = TMicro, color = Fail)
                        }
                    }
                }
            }
        }
        item { DraftSection("工具调用轨迹", "待会话数据接入") }
        item {
            SurfaceCard {
                Text("调用记录暂不可用", style = TH2)
                Spacer(Modifier.height(7.dp))
                Text("离线报告没有完整调用轨迹。连接已交卷会话后，证据地图会展示调用顺序与判据关联。",
                    style = TSmall)
            }
        }
    }
}

@Composable
fun HintsDraftScreen(modifier: Modifier = Modifier, onBack: () -> Unit) {
    DraftPage(modifier) {
        item { BackRow("返回", onBack) }
        item { DraftHeader("GUIDED HELP", "需要一点线索？", "提示分三层，只在你主动领取时展开。") }
        item {
            SurfaceCard(hero = true) {
                Text("先自己试一步。", style = TH1)
                Spacer(Modifier.height(8.dp))
                Text("提示会帮你找方向，不直接替你完成任务。", style = TSmall)
            }
        }
        item { DraftSection("逐级解锁", "答题会话中可领取") }
        item { HintLevel("01", "检查方向", "先确认问题可能落在哪一步。") }
        item { HintLevel("02", "操作线索", "给出下一步可执行的检查动作。") }
        item { HintLevel("03", "回顾问题", "对照流程，找出遗漏的关键判断。") }
        item { DraftHint("本页为离线界面初稿。提示正文仅在答题会话里按顺序领取，不随安装包分发。") }
    }
}

@Composable
fun TransferDraftScreen(modifier: Modifier = Modifier, onBack: () -> Unit) {
    DraftPage(modifier) {
        item { BackRow("返回", onBack) }
        item { DraftHeader("TRANSFER CHECK", "陌生题，见真章。", "把学到的方法带到一题没做过的变体。") }
        item {
            SurfaceCard(hero = true) {
                Text("迁移验证", style = TEyebrow, color = Brand)
                Spacer(Modifier.height(10.dp))
                Text("不靠重复记住答案，\n靠一次新的完成。", style = TH1, lineHeight = 38.sp)
                Spacer(Modifier.height(12.dp))
                Text("候选题由服务端从同骨架、同族、同难度且未做过的变体中选出。", style = TSmall)
            }
        }
        item { DraftSection("验证流程", "结果以新题评分为准") }
        item {
            SurfaceCard {
                DraftProcessLine("1", "领取新变体", "完成原题后出现候选题")
                HorizontalDivider(color = LineSoft, modifier = Modifier.padding(vertical = 13.dp))
                DraftProcessLine("2", "独立完成并提交", "用真实工具调用形成新证据")
                HorizontalDivider(color = LineSoft, modifier = Modifier.padding(vertical = 13.dp))
                DraftProcessLine("3", "查看迁移结果", "通过与否由服务端判据决定")
            }
        }
        item { DraftHint("当前是离线样例，尚无可领取的会话。连接已交卷会话后才显示候选题与领取按钮。") }
    }
}

@Composable
fun QualityDraftScreen(modifier: Modifier = Modifier, onBack: () -> Unit) {
    DraftPage(modifier) {
        item { BackRow("返回", onBack) }
        item { DraftHeader("AUTHOR STUDIO", "任务质量", "给命题者的证据视图。") }
        item {
            SurfaceCard(hero = true) {
                Text("把题目打磨得更可靠。", style = TH1)
                Spacer(Modifier.height(8.dp))
                Text("静态检查、真实提交、判据状态和重评记录放在同一处。", style = TSmall)
            }
        }
        item { DraftSection("质量概览", "需管理端数据") }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                QualityMetric("静态检查", "—", Modifier.weight(1f))
                QualityMetric("提交覆盖", "—", Modifier.weight(1f))
            }
        }
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                QualityMetric("判据四态", "—", Modifier.weight(1f))
                QualityMetric("申诉与重评", "—", Modifier.weight(1f))
            }
        }
        item { DraftHint("管理端统计需要授权。离线初稿只展示布局，不填造样本量或趋势。") }
    }
}

@Composable
private fun DraftPage(
    modifier: Modifier,
    content: androidx.compose.foundation.lazy.LazyListScope.() -> Unit,
) {
    LazyColumn(
        modifier = modifier.fillMaxSize().background(Bg),
        contentPadding = PaddingValues(
            start = PagePadH, end = PagePadH,
            top = PagePadTop, bottom = PagePadBottom,
        ),
        verticalArrangement = Arrangement.spacedBy(ListGap),
        content = content,
    )
}

@Composable
private fun DraftWordmark() {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(20.dp).clip(ContinuousCornerShape(6.dp))
            .background(Brush.linearGradient(listOf(Brand, Color(0xFF77B1F6)))))
        Spacer(Modifier.width(9.dp))
        Text("AGENT ARENA", style = TEyebrow, color = Brand)
    }
}

@Composable
private fun DraftHeader(eyebrow: String, title: String, subtitle: String) {
    Column {
        Text(eyebrow, style = TEyebrow, color = Brand)
        Spacer(Modifier.height(7.dp))
        Text(title, style = TH1)
        Spacer(Modifier.height(7.dp))
        Text(subtitle, style = TSmall)
    }
}

@Composable
private fun DraftSection(title: String, hint: String) {
    Row(Modifier.fillMaxWidth().padding(top = 10.dp),
        verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.SpaceBetween) {
        Text(title, style = TH2)
        Text(hint, style = TMicro)
    }
}

@Composable
private fun MiniStat(label: String, value: String, tint: Color) {
    Column {
        Text(value, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = tint)
        Text(label, style = TMicro)
    }
}

@Composable
private fun CompactAction(
    modifier: Modifier,
    eyebrow: String,
    title: String,
    detail: String,
    tint: Color,
    onClick: () -> Unit,
) {
    Column(
        modifier.clip(CardShape).background(CardBg)
            .border(1.dp, Line, CardShape).clickable(onClick = onClick)
            .padding(16.dp),
    ) {
        Text(eyebrow, style = TEyebrow, color = tint)
        Spacer(Modifier.height(13.dp))
        Text(title, fontSize = 25.sp, fontWeight = FontWeight.SemiBold, color = Ink)
        Spacer(Modifier.height(6.dp))
        Text(detail, style = TMicro, maxLines = 2, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.height(36.dp))
        Spacer(Modifier.height(10.dp))
        Text("查看  ↗", color = tint, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun JourneyStep(number: String, title: String, detail: String, tint: Color, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clip(CardShape).background(CardBg)
            .border(1.dp, Line, CardShape).clickable(onClick = onClick)
            .padding(16.dp), verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(44.dp).clip(ContinuousCornerShape(14.dp))
            .background(tint.copy(alpha = 0.1f)), contentAlignment = Alignment.Center) {
            Text(number, fontSize = 13.sp, color = tint, fontWeight = FontWeight.SemiBold)
        }
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = TH2)
            Spacer(Modifier.height(3.dp))
            Text(detail, style = TMicro, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        Text("›", fontSize = 25.sp, color = Ink3)
    }
}

@Composable
private fun HintLevel(number: String, title: String, subtitle: String) {
    SurfaceCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(number, fontSize = 18.sp, fontWeight = FontWeight.SemiBold,
                color = Brand, modifier = Modifier.width(38.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = TH2)
                Spacer(Modifier.height(3.dp))
                Text(subtitle, style = TMicro)
            }
            Text("待连接", style = TMicro)
        }
    }
}

@Composable
private fun DraftProcessLine(number: String, title: String, detail: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(30.dp).clip(ContinuousCornerShape(10.dp))
            .background(Brand.copy(alpha = 0.1f)), contentAlignment = Alignment.Center) {
            Text(number, color = Brand, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
        }
        Spacer(Modifier.width(13.dp))
        Column {
            Text(title, style = TBody, fontWeight = FontWeight.SemiBold)
            Text(detail, style = TMicro)
        }
    }
}

@Composable
private fun QualityMetric(label: String, value: String, modifier: Modifier) {
    Column(modifier.clip(CardShape).background(CardBg)
        .border(1.dp, Line, CardShape).padding(17.dp)) {
        Text(label, style = TSmall)
        Spacer(Modifier.height(12.dp))
        Text(value, style = TH1, color = Ink3)
    }
}

@Composable
private fun DraftButton(label: String, onClick: () -> Unit) {
    Box(Modifier.fillMaxWidth().height(48.dp).clip(ContinuousCornerShape(16.dp))
        .background(Brand).clickable(onClick = onClick), contentAlignment = Alignment.Center) {
        Text(label, color = Color.White, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun DraftOutlineButton(label: String, onClick: () -> Unit) {
    Box(Modifier.fillMaxWidth().height(46.dp).clip(ContinuousCornerShape(15.dp))
        .border(1.dp, Line, ContinuousCornerShape(15.dp))
        .clickable(onClick = onClick), contentAlignment = Alignment.Center) {
        Text(label, color = Brand, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
    }
}

@Composable
private fun DraftHint(message: String) {
    Text(message, style = TMicro, color = Ink3,
        modifier = Modifier.fillMaxWidth().padding(horizontal = 3.dp, vertical = 6.dp))
}

private fun draftStateColor(state: String): Color = when (state) {
    "pass" -> Pass
    "fail" -> Fail
    "blocked" -> Ink2
    else -> Ink3
}
