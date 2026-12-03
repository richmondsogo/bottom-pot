import React, { useEffect, useRef } from 'react';

interface ParticlePotProps {
  sectionRef?: React.RefObject<HTMLElement | null>;
  className?: string;
}

interface Particle {
  hx: number;
  hy: number;
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  accent: boolean;
}

const SYMBOL_PATH =
  'M171.05 116H236V140H171.05A76 76 0 1 1 171.05 116ZM52 114A44 44 0 0 1 140 114A44 44 0 0 1 52 114Z';

function readJollofActive(): boolean {
  if (typeof document === 'undefined') return false;
  return document.documentElement.dataset.easterTheme === 'jollof';
}

export const ParticlePot: React.FC<ParticlePotProps> = ({ sectionRef, className = '' }) => {
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const cursorRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    const cursorEl = cursorRef.current;
    const ctx = canvas?.getContext('2d') ?? null;
    if (!stage || !canvas || !ctx) return;

    const containerEl = sectionRef?.current ?? stage;
    const reducedMotion =
      typeof window !== 'undefined' &&
      Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    const finePointer =
      typeof window !== 'undefined' &&
      Boolean(window.matchMedia?.('(pointer: fine)').matches);
    const useCustomCursor = finePointer && !reducedMotion;

    const prevStageCursor = stage.style.cursor;
    if (useCustomCursor) {
      stage.style.cursor = 'none';
    }

    let particles: Particle[] = [];
    let w = 0;
    let h = 0;
    let dpr = 1;
    let rafId: number | null = null;
    let inView = true;
    let isJollof = readJollofActive();
    let stageHovered = false;
    let cursorPressed = false;
    const pointer = { x: -9999, y: -9999, vx: 0, vy: 0, active: false };
    const cursorPos = { x: 0, y: 0, initialized: false };

    const updateCursorDom = () => {
      if (!cursorEl || !useCustomCursor) return;
      if (!stageHovered) {
        cursorEl.style.opacity = '0';
        return;
      }
      if (!cursorPos.initialized) {
        cursorPos.x = pointer.x;
        cursorPos.y = pointer.y;
        cursorPos.initialized = true;
      } else {
        cursorPos.x += (pointer.x - cursorPos.x) * 0.32;
        cursorPos.y += (pointer.y - cursorPos.y) * 0.32;
      }
      const scale = cursorPressed ? 0.72 : 1;
      cursorEl.style.opacity = '1';
      cursorEl.style.transform = `translate3d(${cursorPos.x}px, ${cursorPos.y}px, 0) translate(-50%, -50%) scale(${scale})`;
    };

    const draw = () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.save();
      ctx.scale(dpr, dpr);
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        const disp = Math.hypot(p.x - p.hx, p.y - p.hy);
        const energy = Math.min(1, disp / 32);
        if (p.accent || energy > 0.14) {
          const alpha = p.accent ? 0.94 : 0.34 + energy * 0.66;
          if (isJollof) {
            ctx.fillStyle =
              energy > 0.45
                ? `rgba(253, 186, 116, ${alpha})`
                : `rgba(249, 115, 22, ${alpha})`;
          } else {
            ctx.fillStyle = `rgba(34, 229, 104, ${alpha})`;
          }
        } else {
          ctx.fillStyle = isJollof
            ? 'rgba(255, 244, 232, 0.86)'
            : 'rgba(244, 244, 239, 0.86)';
        }
        const radius = p.r + energy * 0.95;
        ctx.beginPath();
        ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    };

    const tick = () => {
      if (reducedMotion || !inView) {
        rafId = null;
        return;
      }
      const radius = 104;
      const spring = 0.082;
      const damping = 0.84;

      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        if (pointer.active) {
          const dx = p.x - pointer.x;
          const dy = p.y - pointer.y;
          const distSq = dx * dx + dy * dy;
          if (distSq > 0.01 && distSq < radius * radius) {
            const dist = Math.sqrt(distSq);
            const t = 1 - dist / radius;
            const repel = t * t * 9.5;
            p.vx += (dx / dist) * repel + pointer.vx * t * 0.14;
            p.vy += (dy / dist) * repel + pointer.vy * t * 0.14;
          }
        }
        p.vx += (p.hx - p.x) * spring;
        p.vy += (p.hy - p.y) * spring;
        p.vx *= damping;
        p.vy *= damping;
        p.x += p.vx;
        p.y += p.vy;
      }

      pointer.vx *= 0.6;
      pointer.vy *= 0.6;
      updateCursorDom();
      draw();
      rafId = requestAnimationFrame(tick);
    };

    const ensureRunning = () => {
      if (!reducedMotion && rafId === null) {
        rafId = requestAnimationFrame(tick);
      }
    };

    const buildParticles = () => {
      const rect = stage.getBoundingClientRect();
      w = Math.max(240, Math.floor(rect.width || 500));
      h = Math.max(200, Math.floor(rect.height || 380));
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = w * dpr;
      canvas.height = h * dpr;

      const off = document.createElement('canvas');
      off.width = w;
      off.height = h;
      const octx = off.getContext('2d');
      if (!octx || typeof Path2D === 'undefined') return;

      const scale = Math.min((w * 0.78) / 216, (h * 0.78) / 152);
      const tx = (w - 216 * scale) / 2 - 20 * scale;
      const ty = (h - 152 * scale) / 2 - 52 * scale;
      octx.save();
      octx.translate(tx, ty);
      octx.scale(scale, scale);
      const path = new Path2D(SYMBOL_PATH);
      octx.fillStyle = '#ffffff';
      octx.fill(path, 'evenodd');
      octx.restore();

      const data = octx.getImageData(0, 0, w, h).data;
      const gap = w < 420 ? 7 : 6;
      const next: Particle[] = [];
      for (let y = 0; y < h; y += gap) {
        for (let x = 0; x < w; x += gap) {
          if (data[(y * w + x) * 4 + 3] > 128) {
            const accent = (x + y) % 4 === 0;
            next.push({
              hx: x,
              hy: y,
              x,
              y,
              vx: 0,
              vy: 0,
              r: accent ? 2.15 : 1.75,
              accent,
            });
          }
        }
      }
      particles = next;
      draw();
    };

    const updatePointer = (clientX: number, clientY: number) => {
      const r = stage.getBoundingClientRect();
      const nx = clientX - r.left;
      const ny = clientY - r.top;
      if (pointer.active) {
        pointer.vx = Math.max(-16, Math.min(16, nx - pointer.x));
        pointer.vy = Math.max(-16, Math.min(16, ny - pointer.y));
      } else {
        pointer.vx = 0;
        pointer.vy = 0;
      }
      pointer.x = nx;
      pointer.y = ny;
      pointer.active = true;
      inView = true;
      ensureRunning();
    };

    const shockwave = (clientX: number, clientY: number) => {
      if (reducedMotion) return;
      const r = stage.getBoundingClientRect();
      const cx = clientX - r.left;
      const cy = clientY - r.top;
      const blastR = 190;
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        const dx = p.x - cx;
        const dy = p.y - cy;
        const dist = Math.max(10, Math.hypot(dx, dy));
        if (dist < blastR) {
          const burst = Math.pow(1 - dist / blastR, 1.2) * 16;
          p.vx += (dx / dist) * burst;
          p.vy += (dy / dist) * burst;
        }
      }
      inView = true;
      ensureRunning();
    };

    const handleMove = (e: PointerEvent) => updatePointer(e.clientX, e.clientY);
    const handleLeave = () => {
      pointer.active = false;
      pointer.vx = 0;
      pointer.vy = 0;
      stageHovered = false;
      cursorPressed = false;
      updateCursorDom();
    };
    const handleStageEnter = (e: PointerEvent) => {
      stageHovered = true;
      cursorPos.initialized = false;
      updatePointer(e.clientX, e.clientY);
      updateCursorDom();
    };
    const handleStageLeave = () => {
      stageHovered = false;
      cursorPressed = false;
      updateCursorDom();
    };
    const handleDown = (e: PointerEvent) => {
      cursorPressed = true;
      stageHovered = true;
      updatePointer(e.clientX, e.clientY);
      shockwave(e.clientX, e.clientY);
      updateCursorDom();
    };
    const handleUp = () => {
      cursorPressed = false;
      updateCursorDom();
    };

    containerEl.addEventListener('pointermove', handleMove, { passive: true });
    containerEl.addEventListener('pointerleave', handleLeave);
    stage.addEventListener('pointerenter', handleStageEnter);
    stage.addEventListener('pointerleave', handleStageLeave);
    stage.addEventListener('pointerdown', handleDown);
    window.addEventListener('pointerup', handleUp);

    // Sync Party Jollof accent live when toggled on <html>
    let themeObserver: MutationObserver | null = null;
    if (typeof MutationObserver !== 'undefined') {
      themeObserver = new MutationObserver(() => {
        const nextJollof = readJollofActive();
        if (nextJollof !== isJollof) {
          isJollof = nextJollof;
          draw();
        }
      });
      themeObserver.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ['data-easter-theme', 'class'],
      });
    }

    buildParticles();
    ensureRunning();

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => buildParticles());
      resizeObserver.observe(stage);
    }

    let intersectionObserver: IntersectionObserver | null = null;
    if (!reducedMotion && typeof IntersectionObserver !== 'undefined') {
      intersectionObserver = new IntersectionObserver(
        ([entry]) => {
          inView = Boolean(entry?.isIntersecting);
          if (inView) ensureRunning();
          else if (rafId !== null) {
            cancelAnimationFrame(rafId);
            rafId = null;
          }
        },
        { threshold: 0, rootMargin: '180px 0px' }
      );
      intersectionObserver.observe(containerEl);
    }

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      stage.style.cursor = prevStageCursor;
      containerEl.removeEventListener('pointermove', handleMove);
      containerEl.removeEventListener('pointerleave', handleLeave);
      stage.removeEventListener('pointerenter', handleStageEnter);
      stage.removeEventListener('pointerleave', handleStageLeave);
      stage.removeEventListener('pointerdown', handleDown);
      window.removeEventListener('pointerup', handleUp);
      themeObserver?.disconnect();
      resizeObserver?.disconnect();
      intersectionObserver?.disconnect();
    };
  }, [sectionRef]);

  return (
    <div
      ref={stageRef}
      data-testid="particle-pot"
      aria-hidden="true"
      className={`relative w-full h-[260px] md:h-[400px] touch-none select-none ${className}`}
    >
      <canvas ref={canvasRef} className="block w-full h-full" />
      <div
        ref={cursorRef}
        data-testid="particle-pot-cursor"
        className="pointer-events-none absolute top-0 left-0 z-20 size-7 rounded-full border border-[var(--neon)]/75 bg-[var(--neon)]/10 backdrop-blur-[2px] flex items-center justify-center opacity-0 transition-opacity duration-150 will-change-transform"
      >
        <span className="size-1 rounded-full bg-[var(--neon)]" />
      </div>
    </div>
  );
};
