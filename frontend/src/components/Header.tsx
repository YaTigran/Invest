import { Moon, Sun } from 'lucide-react';
import { CURRENCIES, type Currency } from '../api/types';
import { useApp } from '../lib/app';
import { CURRENCY_SYMBOL } from '../lib/format';
import type { Route } from '../lib/useHashRoute';
import { HeaderRates } from './HeaderRates';
import { cn } from './ui/cn';
import { Segmented } from './ui/Segmented';

const NAV: { route: Route; label: string }[] = [
  { route: 'dashboard', label: 'Обзор' },
  { route: 'profit', label: 'Прибыль' },
  { route: 'accounts', label: 'Счета' },
  { route: 'operations', label: 'Операции' },
  { route: 'rates', label: 'Курсы валют' },
];

export function Header({ route, go }: { route: Route; go: (r: Route) => void }) {
  const { currency, setCurrency, theme, toggleTheme } = useApp();
  return (
    <header className="sticky top-0 z-40 border-b border-line bg-bg/75 backdrop-blur-xl">
      <div className="mx-auto flex h-14 max-w-[1240px] items-center gap-6 px-8 min-[1360px]:gap-8">
        <a href="#/dashboard" className="focus-ring flex items-center gap-2.5 rounded-md">
          <Logo />
          <span className="text-[15px] font-semibold tracking-tight">Капитал</span>
        </a>

        <nav className="flex items-center gap-1">
          {NAV.map((n) => (
            <button
              key={n.route}
              onClick={() => go(n.route)}
              className={cn(
                'focus-ring relative h-8 whitespace-nowrap rounded-md px-3 text-[13px] font-medium transition-colors',
                route === n.route ? 'text-fg' : 'text-muted hover:text-fg',
              )}
            >
              {n.label}
              {route === n.route && <span className="absolute inset-x-3 -bottom-[13px] h-[2px] rounded-full bg-fg" />}
            </button>
          ))}
        </nav>

        <div className="ml-auto flex items-center gap-3">
          <HeaderRates onOpen={() => go('rates')} />
          <span className="h-5 w-px bg-line" aria-hidden />
          <span className="hidden text-xs text-subtle min-[1360px]:inline">Валюта отчёта</span>
          <Segmented<Currency>
            ariaLabel="Валюта отчёта"
            value={currency}
            onChange={setCurrency}
            options={CURRENCIES.map((c) => ({
              value: c,
              label: (
                <>
                  <span className="text-subtle">{CURRENCY_SYMBOL[c]}</span>
                  {c}
                </>
              ),
            }))}
          />
          <button
            onClick={toggleTheme}
            className="focus-ring flex h-8 w-8 items-center justify-center rounded-lg border border-line text-muted transition-colors hover:bg-surface-2 hover:text-fg"
            aria-label={theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}
            title={theme === 'dark' ? 'Светлая тема' : 'Тёмная тема'}
          >
            {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </div>
    </header>
  );
}

function Logo() {
  return (
    <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-gradient-to-br from-[#338ced] to-[#6a4ce2] shadow-[0_0_0_1px_rgb(255_255_255/0.1)_inset,0_4px_12px_-2px_rgb(51_140_237/0.5)]">
      <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="white" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
        <path d="M4 16l5-6 4 3 7-8" />
      </svg>
    </span>
  );
}
