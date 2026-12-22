// 只整理显示用的题名，搜索、复制和评测仍用原文。
const shortTags: Record<string, string> = {
  '参数专项': '工具参数校验',
  '调试向': '调试',
  '定位向': '错误定位',
  '重试专项': '重试',
  '信息不全，先确认再动手': '需求澄清',
  '规则只在工具里，先取再用': '查询规则',
  '资料库里有三份，出处要写对那一份': '核对出处',
  '先把工单的约束取回来，再动手': '查询约束',
};

export function taskParts(title: string) {
  const match = /^(.+?)（([^（）]+)）$/.exec(title);
  const tags = match ? match[2].split(/\s*·\s*/).map(t => shortTags[t] ?? t) : [];
  return { name: match?.[1] ?? title, tags };
}

export function TaskTitle({ title, skill, compact }: { title: string; skill?: string; compact?: boolean }) {
  const { name, tags } = taskParts(title);
  const labels = Array.from(new Set(skill ? [skill, ...tags] : tags));
  return <span className="task-title" title={title}>
    {name}
    {labels.length > 0 && <span className="task-labels">
      {(compact ? labels.slice(0, 1) : labels).map(tag => <span key={tag}>{tag}</span>)}
    </span>}
  </span>;
}
