import { useState } from 'react';
import { Moon, Sun } from 'lucide-react';

// Light / dark switch. The choice is kept in localStorage; public/theme-init.js applies it before first paint.
const STORAGE_KEY = 'cc-theme';

export default function ThemeToggle({ className = '' }) {
    const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'));

    const toggle = () => {
        const next = !dark;
        document.documentElement.classList.toggle('dark', next);
        try {
            localStorage.setItem(STORAGE_KEY, next ? 'dark' : 'light');
        } catch {
            /* storage blocked: still switches for this visit */
        }
        setDark(next);
    };

    const label = dark ? 'Switch to light mode' : 'Switch to dark mode';
    return (
        <button
            type="button"
            onClick={toggle}
            aria-label={label}
            title={label}
            className={`grid h-9 w-9 place-items-center rounded-full border border-slate-200 bg-white text-slate-600 transition-colors hover:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-500/40 ${className}`}
        >
            {dark ? <Sun className="h-4 w-4 text-amber-400" /> : <Moon className="h-4 w-4" />}
        </button>
    );
}
