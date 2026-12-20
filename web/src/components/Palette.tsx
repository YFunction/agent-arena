import React, { useLayoutEffect, useRef, useState } from 'react';

const presets = [
  ['海蓝', '#1777ff', '#60a5fa'],
  ['松绿', '#008269', '#34d399'],
  ['紫藤', '#7952ce', '#b49aff'],
  ['玫瑰', '#cb3867', '#ff8fb6'],
  ['琥珀', '#b95b05', '#ffbf52'],
];
const valid = (color: unknown): color is string =>
  typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color);

function luminance(hex: string) {
  return [0.2126, 0.7152, 0.0722].reduce((sum, weight, i) => {
    const v = parseInt(hex.slice(i * 2 + 1, i * 2 + 3), 16) / 255;
    return sum + weight * (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
  }, 0);
}

export function Palette({ dark }: { dark: boolean }) {
  const key = dark ? 'arena-palette-dark' : 'arena-palette-light';
  const fallback = dark ? '#ffbf52' : '#1777ff';
  const dialog = useRef<HTMLDialogElement>(null);
  const [saved, setSaved] = useState(() => {
    try {
      const item = JSON.parse(localStorage.getItem(key) ?? 'null');
      if (valid(item?.accent) && valid(item?.tint)) return { accent: item.accent, tint: item.tint };
    } catch { /* Unavailable storage or an older preference. */ }
    return null;
  });
  const [draft, setDraft] = useState(saved);
  const [storageError, setStorageError] = useState(false);
  const colors = draft ?? { accent: fallback, tint: dark ? '#315282' : '#729ed5' };
  const ready = valid(colors.accent) && valid(colors.tint);
  useLayoutEffect(() => {
    if (!draft || !ready) return;
    const { accent, tint } = draft;
    const root = document.documentElement.style;
    const lightness = luminance(accent);
    const ink = lightness > .179 ? '#000' : '#fff';
    // Keep colored links readable even if the button uses a very pale or dark swatch.
    const link = dark ? (lightness < .28 ? 'color-mix(in srgb, ' + accent + ', white 64%)' : accent)
      : (lightness > .15 ? 'color-mix(in srgb, ' + accent + ', black 62%)' : accent);
    const bg = 'color-mix(in srgb, ' + tint + ' 9%, ' + (dark ? '#0c1019' : '#fff') + ')';
    const surface = 'color-mix(in srgb, ' + tint + ' 3%, ' + (dark ? '#141b28' : '#fff') + ')';
    const variables: Record<string, string> = {
      '--headline-start': link, '--headline-end': link, '--color-accent': link, '--palette-fill': accent, '--palette-ink': ink,
      '--color-accent-soft': 'color-mix(in srgb, ' + accent + ' 14%, ' + surface + ')',
      '--color-bg-secondary': bg, '--color-bg-input': bg, '--phosphor-bg': bg,
      '--color-bg-primary': surface, '--color-bg-elevated': surface, '--phosphor-surface': surface,
      '--color-bg-glass-white': surface, '--color-bg-body-glow': 'transparent',
      '--palette-glow': 'color-mix(in srgb, ' + tint + ' 18%, transparent)',
      '--brand-mark-from': accent, '--brand-mark-to': accent, '--color-info': link,
    };
    for (const [name, value] of Object.entries(variables)) root.setProperty(name, value);
    return () => { for (const name of Object.keys(variables)) root.removeProperty(name); };
  }, [draft, ready, dark]);

  function save() {
    try {
      if (draft) localStorage.setItem(key, JSON.stringify(draft));
      else localStorage.removeItem(key);
      setSaved(draft);
      dialog.current?.close();
    } catch { setStorageError(true); }
  }

  return <>
    <button className="palette-open" aria-label="自定义配色" title="自定义配色" onClick={() => {
      setStorageError(false); setDraft(saved); dialog.current?.showModal();
    }}>
      <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
        <path d="M12 2a10 10 0 1 0 0 20c2 0 2.5-1.7 1.5-3.2S13 15 15 15h2a5 5 0 0 0 5-5c0-4.4-5-8-10-8Z"/>
        <circle cx="6.5" cy="12" r="1"/><circle cx="10" cy="7" r="1"/><circle cx="16" cy="8" r="1"/>
      </svg>
    </button>
    <dialog ref={dialog} className="palette" aria-label="自定义配色" onCancel={() => setDraft(saved)}>
      <h2>自定义配色</h2>
      <p>仅保存在此浏览器，浅色与深色模式分别设置。</p>
      <div className="swatches">
        {presets.map(([name, light, night]) => {
          const hex = dark ? night : light;
          return <button key={name} aria-pressed={colors.accent.toLowerCase() === hex && colors.tint === hex}
            onClick={() => setDraft({ accent: hex, tint: hex })}>
            <i style={{ background: hex }}/>{name}
          </button>;
        })}
      </div>
      {(['accent', 'tint'] as const).map(field => {
        const label = field === 'accent' ? '主题色' : '背景色调';
        const update = (value: string) => setDraft({ ...colors, [field]: value });
        return <div className="palette-field" key={field}>
          <span>{label}</span>
          <input type="color" aria-label={label} value={valid(colors[field]) ? colors[field] : fallback}
            onChange={event => update(event.target.value)}/>
          <input aria-label={label + '色值'} value={colors[field]} maxLength={7} spellCheck={false}
            aria-invalid={!valid(colors[field])} onChange={event => update(event.target.value)}/>
        </div>;
      })}
      {!ready && <p role="alert">请输入六位十六进制色值，例如 #1777FF。</p>}
      {storageError && <p role="alert">浏览器不允许保存本地设置。</p>}
      <footer>
        <button onClick={() => setDraft(null)}>恢复默认</button>
        <button onClick={() => { setDraft(saved); dialog.current?.close(); }}>取消</button>
        <button disabled={!ready} onClick={save}>保存</button>
      </footer>
    </dialog>
  </>;
}
