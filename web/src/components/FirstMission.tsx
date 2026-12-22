import React, { useEffect, useRef, useState } from 'react';
import { Button } from './Primitives';

// 入门体验只在本地运行，不写正式会话的调用记录。
const forecast = {
  武汉: { weather: '晴', rain: 5 },
  杭州: { weather: '阵雨', rain: 80 },
};

export function WeatherIcon() {
  return <svg viewBox="0 0 172 130" fill="none" className="weather-icon" aria-hidden="true">
    <circle cx="95" cy="67" r="59" fill="currentColor" opacity=".07"/>
    <g stroke="#ffb533" strokeWidth="5" strokeLinecap="round">
      {Array.from({length: 8}, (_, i) => <path key={i} transform={`rotate(${i * 45} 108 49)`} d="M108 7v7"/>)}
      <circle cx="108" cy="49" r="25" fill="#ffcf55"/>
    </g>
    <path fill="var(--color-bg-primary)" stroke="currentColor" strokeWidth="4" d="M43 103a21 21 0 0 1-2-42 31 31 0 0 1 59 8 17 17 0 1 1 6 34Z"/>
    <path stroke="currentColor" strokeLinecap="round" strokeWidth="5" d="M61 71v4m21-4v4"/>
    <path stroke="currentColor" strokeLinecap="round" strokeWidth="3" d="M66 82q6 6 12 0M44 115h55m10 0h8"/>
  </svg>;
}

export function FirstMission({ onClose, onStart }: { onClose: () => void; onStart: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [step, setStep] = useState(0);
  const [city, setCity] = useState<keyof typeof forecast>('武汉');
  const [feedback, setFeedback] = useState('');
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);
  const advance = () => { setStep(step + 1); setFeedback(''); };
  const result = forecast[city];

  return <dialog ref={dialog} className="first-mission" aria-labelledby="mission-title" onCancel={onClose}>
    <header>
      <b>模拟练习（不计分）</b>
      <button type="button" onClick={onClose} aria-label="退出体验">×</button>
    </header>
    <progress aria-label="体验进度" max={3} value={step}/>
    <h2 id="mission-title">{['缺了什么信息？', '把城市交给天气工具', '让助手根据结果作答', '你的助手学会了先问再查'][step]}</h2>
    <div className="mission-chat">
      <p>我　今天适合去室外打球吗？</p>
      {step > 0 && <><p>助手　你在哪座城市？</p><p>我　在{step === 1 ? <select aria-label="所在城市" value={city}
        onChange={e => setCity(e.target.value as keyof typeof forecast)}>
        {Object.keys(forecast).map(name => <option key={name}>{name}</option>)}
      </select> : city}。</p></>}
      {step >= 3 && <p>助手　{city}今天{result.weather}，降雨概率 {result.rain}%。{result.rain > 50 ? '建议改去室内球馆。' : '可以安排室外活动。'}</p>}
    </div>
    {step === 0 && <>
      <p>助手应该先做什么？</p>
      <div className="mission-options">
        <Button variant="secondary" onClick={() => setFeedback('城市留空会让工具报错。先向用户要到这个必填参数，再调用工具。')}>直接查询天气</Button>
        <Button variant="secondary" onClick={advance}>问清所在城市</Button>
        <Button variant="secondary" onClick={() => setFeedback('猜一个城市也能查到天气，但很可能和用户所在的地方无关。')}>默认查询北京</Button>
      </div>
    </>}
    {step === 1 && <p>切换城市，看看参数的变化。</p>}
    {step > 0 && <pre>get_weather({JSON.stringify({city})}){step >= 2 && `\n→ ${result.weather}，降雨概率 ${result.rain}%`}</pre>}
    {step === 1 && <Button onClick={advance}>运行模拟工具 →</Button>}
    {step === 2 && <>
      <p>只看这次返回的降雨概率，你会怎么建议？</p>
      <div className="mission-options">{['去室外打球', '改去室内球馆'].map((choice, i) =>
        <Button key={choice} variant="secondary" onClick={() => (i === 1) === (result.rain > 50)
          ? advance() : setFeedback(`再看看工具返回的 ${result.rain}% 降雨概率。哪种场地更合适？`)}>{choice}</Button>)}</div>
    </>}
    {step === 3 && <>
      <p>正式练习会记录每次调用。</p>
      <div className="mission-options"><Button onClick={onStart}>进入当前练习 →</Button>
        <Button variant="secondary" onClick={() => setStep(0)}>换个城市再试</Button></div>
    </>}
    <div role="status">{feedback}</div>
  </dialog>;
}

export function ParameterDrill() {
  const [limit, setLimit] = useState('10');
  const [checked, setChecked] = useState(false);
  return <details className="parameter-drill">
    <summary>参数练习（不计分）</summary>
    <p>新接口每页最多返回 5 条。要一次取满第一页，该怎样修改请求？</p>
    <form onSubmit={e => { e.preventDefault(); setChecked(true); }}>
      <label>offset = 0，limit = <input type="number" aria-label="每页条数" value={limit}
        onChange={e => { setLimit(e.target.value); setChecked(false); }} /></label>
      <Button variant="secondary" type="submit">检查参数</Button>
    </form>
    <div role="status">{checked && (Number(limit) === 5 ? '正确！先读工具说明，再决定每页取多少条。'
      : !limit ? '缺少必填参数 limit。' : Number(limit) > 5 ? '超过了这个接口允许的上限。' : '要取满一页，试试允许的最大值。')}</div>
  </details>;
}
