'use client';

import type { ReactNode } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Factory, Gem, PencilRuler } from 'lucide-react';
import { cn } from '@/lib/utils';

const NAV = [
  { href: '/', label: 'Tasarım', icon: PencilRuler },
  { href: '/production', label: 'Üretim', icon: Factory },
  { href: '/production/new-stone', label: 'Yeni taş', icon: Gem },
] as const;

/** Bütün ekranların ortak üst çubuğu: solda ekranlar, sağda ekrana özel durum ve düğmeler. */
export default function AppHeader({ children }: { children?: ReactNode }) {
  const path = usePathname();
  return (
    <header className="z-30 flex h-14 shrink-0 items-center gap-3 border-b border-border bg-card px-4">
      <span className="hidden text-sm font-semibold tracking-tight md:block">IO-CAM</span>
      <nav aria-label="Ekranlar" className="flex items-center gap-1 rounded-lg bg-background p-1">
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = path === href;
          return (
            <Link
              key={href}
              href={href}
              aria-current={active ? 'page' : undefined}
              className={cn(
                'flex h-8 items-center gap-2 rounded-md px-3 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
                active ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              <Icon className="h-4 w-4" aria-hidden />
              <span className={active ? '' : 'hidden sm:inline'}>{label}</span>
            </Link>
          );
        })}
      </nav>
      <div className="flex min-w-0 flex-1 items-center justify-end gap-2">{children}</div>
    </header>
  );
}

export function StatusDot({ tone, children }: { tone: 'ok' | 'warn' | 'bad' | 'idle'; children: ReactNode }) {
  const color = { ok: 'bg-emerald-400', warn: 'bg-amber-400', bad: 'bg-red-500', idle: 'bg-muted-foreground' }[tone];
  return (
    <span className="inline-flex items-center gap-2 whitespace-nowrap text-sm text-muted-foreground">
      <span className={cn('h-2 w-2 rounded-full', color)} aria-hidden />
      {children}
    </span>
  );
}
