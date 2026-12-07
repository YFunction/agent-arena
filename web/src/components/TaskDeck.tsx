import React, { useLayoutEffect, useRef, useState } from 'react';

export interface TaskDeckCard {
  id: string;
  tone: 'past' | 'today' | 'next' | 'review' | 'transfer';
  label: string;
  title: string;
  metric?: string;
  status?: string;
  subtitle?: string;
  action: string;
  onAction: () => void;
}

type Motion = { x: number; y: number; scale: number; rotate: number };
type Pose = Motion & { z: number };

const ART: Record<TaskDeckCard['tone'], string> = {
  today: '/deck/current.webp',
  past: '/deck/last.webp',
  review: '/deck/review.webp',
  next: '/deck/next.webp',
  transfer: '/deck/next.webp',
};

const motionKeys = ['x', 'y', 'scale', 'rotate'] as const;

function pose(index: number, active: number, count: number, dragX: number, mobile: boolean): Pose {
  const distance = (index - active + count) % count;
  const offset = distance > 0 && distance === count - 1 ? -1 : distance;
  const spread = mobile ? 74 : 126;
  const progress = Math.max(-1, Math.min(1, dragX / 180));
  const isPromoted = Math.abs(dragX) >= 140;
  if (offset === 0) {
    const dampenedX = dragX * (1 - Math.min(0.35, Math.abs(dragX) / 480));
    return { x: dampenedX, y: Math.abs(dragX) * .06, scale: 1 - Math.abs(progress) * .05, rotate: dragX * .038, z: isPromoted ? 24 : 40 };
  }
  if (offset === -1) {
    const pull = progress > 0 ? progress : progress * .25;
    return { x: -spread + pull * spread * .65, y: 16 - Math.max(0, pull) * 10, scale: .88 + Math.max(0, pull) * .06, rotate: -7.5 + pull * 4.5, z: dragX > 140 ? 45 : 25 };
  }
  if (offset === 1) {
    const pull = progress < 0 ? -progress : -progress * .25;
    return { x: spread - pull * spread * .65, y: 16 - Math.max(0, pull) * 10, scale: .88 + Math.max(0, pull) * .06, rotate: 7.5 - pull * 4.5, z: dragX < -140 ? 45 : 25 };
  }
  const layer = offset - 2;
  return { x: layer * 13 + dragX * .08, y: -38 - layer * 9, scale: .86 - layer * .025, rotate: 2 + layer * 2, z: 10 - layer };
}

export const TaskDeck: React.FC<{ cards: TaskDeckCard[] }> = ({ cards }) => {
  const [activeId, setActiveId] = useState(() => cards.find((card) => card.tone === 'today')?.id ?? cards[0]?.id);
  const activeIndex = Math.max(0, cards.findIndex((card) => card.id === activeId));
  const activeRef = useRef(activeIndex);
  activeRef.current = activeIndex;
  const stageRef = useRef<HTMLDivElement>(null);
  const cardRefs = useRef<(HTMLElement | null)[]>([]);
  const cardPositions = useRef<number[]>([]);
  const animateRef = useRef<() => void>(() => {});
  const drag = useRef<{
    pointerId: number;
    cardIndex: number;
    startX: number;
    startY: number;
    originX: number;
    x: number;
    lastTime: number;
    velocity: number;
    moved: boolean;
    action: HTMLButtonElement | null;
  }>();
  const suppressClick = useRef(false);
  const cardKey = cards.map((card) => card.id).join('|');

  useLayoutEffect(() => {
    const stage = stageRef.current;
    const firstCard = cardRefs.current[0];
    if (!stage || !firstCard) return;
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    let stageWidth = stage.clientWidth;
    let cardWidth = firstCard.offsetWidth;
    let cardHeight = firstCard.offsetHeight;
    let mobile = window.innerWidth < 640;

    const halfWidth = (state: Motion) => {
      const radians = state.rotate * Math.PI / 180;
      return state.scale * (cardWidth * Math.abs(Math.cos(radians)) + cardHeight * Math.abs(Math.sin(radians))) / 2;
    };

    const fitBackgroundCard = (target: Pose) => {
      const limit = Math.max(0, stageWidth / 2 - halfWidth(target) - 8);
      return { ...target, x: Math.max(-limit, Math.min(limit, target.x)) };
    };

    const render = (index: number, state: Motion, z: number, isIncoming: boolean) => {
      const element = cardRefs.current[index];
      if (!element) return;
      cardPositions.current[index] = state.x;
      element.style.setProperty('--card-depth', String(z));
      if (isIncoming) element.dataset.incoming = 'true';
      else delete element.dataset.incoming;
      const isFront = index === activeRef.current;
      const exitRatio = Math.max(0, Math.min(1, (Math.abs(state.x) - 20) / 60));
      const contentOpacity = isIncoming ? 1 : isFront ? Math.max(0, 1 - exitRatio) : 0;
      element.style.setProperty('--card-content-opacity', contentOpacity.toFixed(3));
      element.style.setProperty('--card-content-vis', contentOpacity <= 0.01 ? 'hidden' : 'visible');
      element.style.transform = `translate3d(${state.x.toFixed(2)}px, ${state.y.toFixed(2)}px, 0) scale(${state.scale.toFixed(4)}) rotate(${state.rotate.toFixed(2)}deg)`;
    };

    const motion = cards.map((_, index) => {
      const initial = fitBackgroundCard(pose(index, activeRef.current, cards.length, 0, mobile));
      render(index, initial, initial.z, false);
      return initial;
    });

    let frame = 0;
    let lastFrame = 0;
    const tick = (now: number) => {
      frame = 0;
      const ease = 1 - Math.exp(-Math.min(48, now - lastFrame) / 170);
      lastFrame = now;
      const gesture = drag.current?.moved && !reducedMotion.matches ? drag.current : undefined;
      const dragXVal = gesture ? gesture.x : 0;
      const incomingIdx = cards.length > 1 && Math.abs(dragXVal) > 4
        ? (activeRef.current + (dragXVal < 0 ? 1 : -1) + cards.length) % cards.length
        : -1;
      let moving = false;
      motion.forEach((state, index) => {
        const isFront = index === activeRef.current;
        const dragX = gesture ? gesture.x + (isFront ? gesture.originX : 0) : 0;
        const poseTarget = pose(index, activeRef.current, cards.length, dragX, mobile);
        const target = isFront ? poseTarget : fitBackgroundCard(poseTarget);
        const direct = reducedMotion.matches || (isFront && !!gesture);
        for (const key of motionKeys) {
          const delta = target[key] - state[key];
          const tolerance = key === 'scale' ? .0005 : key === 'rotate' ? .01 : .05;
          if (direct || Math.abs(delta) <= tolerance) {
            state[key] = target[key];
          } else {
            state[key] += delta * ease;
            moving = true;
          }
        }
        render(index, state, target.z, index === incomingIdx);
      });
      if (moving) frame = window.requestAnimationFrame(tick);
    };

    animateRef.current = () => {
      if (frame) return;
      lastFrame = performance.now();
      frame = window.requestAnimationFrame(tick);
    };
    const resize = () => {
      stageWidth = stage.clientWidth;
      cardWidth = firstCard.offsetWidth;
      cardHeight = firstCard.offsetHeight;
      mobile = window.innerWidth < 640;
      animateRef.current();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(stage);
    observer.observe(firstCard);
    return () => {
      window.cancelAnimationFrame(frame);
      observer.disconnect();
      animateRef.current = () => {};
    };
  }, [cardKey]);

  if (!cards.length) return null;

  const chooseCard = (index: number) => {
    const next = (index + cards.length) % cards.length;
    activeRef.current = next;
    setActiveId(cards[next].id);
    animateRef.current();
  };

  const finishDrag = (event: React.PointerEvent, cancelled = false) => {
    const gesture = drag.current;
    if (!gesture || gesture.pointerId !== event.pointerId) return;
    drag.current = undefined;
    suppressClick.current = gesture.moved;
    // A WebView can suppress the synthesized click when a tap follows a swipe.
    if (!cancelled && !gesture.moved && event.pointerType === 'touch'
      && gesture.action?.contains(event.target as Node)
      && gesture.cardIndex === activeRef.current
      && Math.abs(event.clientY - gesture.startY) < 10) {
      suppressClick.current = true;
      cards[gesture.cardIndex].onAction();
      return;
    }
    if (!cancelled && !gesture.moved && gesture.cardIndex !== activeRef.current) {
      chooseCard(gesture.cardIndex);
      suppressClick.current = true;
      return;
    }
    const flick = performance.now() - gesture.lastTime < 90 ? gesture.velocity : 0;
    if (!cancelled && gesture.moved && (gesture.x < -70 || flick < -.35)) chooseCard(activeRef.current + 1);
    else if (!cancelled && gesture.moved && (gesture.x > 70 || flick > .35)) chooseCard(activeRef.current - 1);
    else animateRef.current();
  };

  return (
    <section className={`task-deck task-deck--${cards[activeIndex].tone}`} aria-label="任务卡牌">
      <div
        ref={stageRef}
        className="task-deck__stage"
        role="region"
        aria-label="进度卡片"
        tabIndex={0}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
          event.preventDefault();
          chooseCard(activeRef.current + (event.key === 'ArrowRight' ? 1 : -1));
        }}
        onWheel={(event) => {
          if (Math.abs(event.deltaX) > 28) chooseCard(activeRef.current + (event.deltaX > 0 ? 1 : -1));
        }}
        onPointerDown={(event) => {
          if (event.button !== 0 || drag.current) return;
          suppressClick.current = false;
          const target = event.target as HTMLElement;
          const card = target.closest<HTMLElement>('.task-deck__card');
          if (!card || cards.length < 2) return;
          drag.current = {
            pointerId: event.pointerId,
            cardIndex: Number(card.dataset.index),
            startX: event.clientX,
            startY: event.clientY,
            originX: cardPositions.current[activeRef.current] ?? 0,
            x: 0,
            lastTime: performance.now(),
            velocity: 0,
            moved: false,
            action: target.closest<HTMLButtonElement>('.task-deck__action'),
          };
        }}
        onPointerMove={(event) => {
          const gesture = drag.current;
          if (!gesture || gesture.pointerId !== event.pointerId) return;
          const now = performance.now();
          const x = event.clientX - gesture.startX;
          gesture.velocity = (x - gesture.x) / Math.max(1, now - gesture.lastTime);
          if (!gesture.moved && Math.abs(x) > 4) {
            event.currentTarget.setPointerCapture(event.pointerId);
            gesture.moved = true;
          }
          gesture.x = x;
          gesture.lastTime = now;
          animateRef.current();
        }}
        onPointerUp={(event) => finishDrag(event)}
        onPointerCancel={(event) => finishDrag(event, true)}
        onLostPointerCapture={(event) => {
          if (event.target === event.currentTarget) finishDrag(event, true);
        }}
        onPointerLeave={(event) => {
          if (!drag.current?.moved) finishDrag(event, true);
        }}
        onClickCapture={(event) => {
          if (suppressClick.current && event.detail > 0) {
            event.preventDefault();
            event.stopPropagation();
          }
          suppressClick.current = false;
        }}
      >
        {cards.map((card, index) => {
          const isFront = index === activeIndex;
          const status = card.status ?? (card.metric ? `得分 ${card.metric}` : card.tone === 'next' ? '' : card.tone === 'transfer' ? '可换题' : '待复习');
          return (
            <article
              ref={(element) => { cardRefs.current[index] = element; }}
              key={card.id}
              className={`task-deck__card task-deck__card--${card.tone}`}
              data-index={index}
              data-active={isFront}
              aria-hidden={!isFront || undefined}
            >
              <span className="task-deck__badge">{card.label}{status && ` · ${status}`}</span>
              <div className="task-deck__image"><img src={ART[card.tone]} alt="" draggable={false} /></div>
              <div className="task-deck__copy">
                <div><h2>{card.title}</h2>{card.subtitle && <p>{card.subtitle}</p>}</div>
                <button className="task-deck__action" type="button" tabIndex={isFront ? undefined : -1} onClick={card.onAction}>
                  {card.action}<span aria-hidden="true">→</span>
                </button>
              </div>
            </article>
          );
        })}
      </div>
      {cards.length > 1 && (
        <div className="task-deck__pages" aria-label="切换卡牌">
          {cards.map((card, index) => (
            <button key={card.id} type="button" className={index === activeIndex ? 'is-active' : ''} aria-label={`第 ${index + 1} 张：${card.label}`} aria-current={index === activeIndex ? 'true' : undefined} onClick={() => chooseCard(index)}><span /></button>
          ))}
        </div>
      )}
    </section>
  );
};
