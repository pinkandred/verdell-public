import { Monitor, Moon, Sun } from 'lucide-react';
import { usePresentation, type AppearanceMode } from '../../services/presentation';

export function ThemeControl() {
  const { appearance = 'system', setAppearance } = usePresentation();
  const Icon = appearance === 'dark' ? Moon : appearance === 'light' ? Sun : Monitor;
  return <label className="theme-control" title="Appearance">
    <Icon size={14} aria-hidden="true" />
    <select aria-label="Appearance" value={appearance} onChange={e => setAppearance(e.target.value as AppearanceMode)}>
      <option value="light">Light</option><option value="dark">Dark</option><option value="system">System</option>
    </select>
  </label>;
}
