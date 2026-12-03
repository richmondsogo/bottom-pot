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

export const ParticlePot: React.FC<ParticlePotProps> = ({ sectionRef, className = '' }) => {
  const stageRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d') ?? null;
    if (!stage || !canvas || !ctx) return;

    const containerEl = sectionRef?.current ?? stage;
    const reducedMotion =
      typeof window !== 'undefined' &&
      Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

    let particles: Particle[] = [];
    let w = 0;
    let h = 0;
    let dpr = 1;
    let rafId: number | null = null;
    let inView = true;
    const pointer = { x: -9999, y: -9999, vx: 0, vy: 0, active: false };

    const draw = () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.save();
      ctx.scale(dpr, dpr);
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        const disp = Math.hypot(p.x - p.hx, p.y - p.hy);
        const energy = Math.min(1, disp / 32);
        if (p.accent || energy > 0.14) {
          const gAlpha = p.accent ? 0.94 : 0.34 + energy * 0.66;
          ctx.fillStyle = `rgba(34, 229, 104, ${gAlpha})`;
        } else {
          ctx.fillStyle = 'rgba(244, 244, 239, 0.86)';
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
    };
    const handleDown = (e: PointerEvent) => {
      updatePointer(e.clientX, e.clientY);
      shockwave(e.clientX, e.clientY);
    };

    containerEl.addEventListener('pointermove', handleMove, { passive: true });
    containerEl.addEventListener('pointerleave', handleLeave);
    stage.addEventListener('pointerdown', handleDown);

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
      containerEl.removeEventListener('pointermove', handleMove);
      containerEl.removeEventListener('pointerleave', handleLeave);
      stage.removeEventListener('pointerdown', handleDown);
      resizeObserver?.disconnect();
      intersectionObserver?.disconnect();
    };
  }, [sectionRef]);

  return (
    <div
      ref={stageRef}
      data-testid="particle-pot"
      aria-hidden="true"
      className={`relative w-full h-[260px] md:h-[400px] cursor-crosshair touch-none select-none ${className}`}
    >
      <canvas ref={canvasRef} className="block w-full h-full" />
    </div>
  );
};
