import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { describe, expect, it } from 'vitest';

const css = readFileSync('src/theme/verdell.css', 'utf8');
const boot = readFileSync('index.html', 'utf8').match(/<script>([\s\S]*?)<\/script>/)![1];
function start(stored: Record<string, string>, dark: boolean, blocked = false) {
  const attrs: Record<string, string> = {};
  runInNewContext(boot, {
    localStorage: { getItem: (key: string) => { if (blocked) throw new Error('Unavailable'); return stored[key] ?? null; } },
    window: { matchMedia: () => ({ matches: dark }) },
    document: { getElementById: () => ({ setAttribute() {} }), documentElement: { setAttribute: (key: string, value: string) => { attrs[key] = value; }, classList: { toggle() {} } } },
  });
  return attrs['data-appearance'];
}

describe('Verdell before first paint', () => {
  it('honors explicit local dark even with stale light settings and a light OS', () => {
    expect(start({ 'verdell-appearance': 'dark', verdell_presentation_settings: '{"appearance":"light"}' }, false)).toBe('dark');
  });
  it('honors explicit light with a dark OS', () => {
    expect(start({ 'verdell-appearance': 'light' }, true)).toBe('light');
  });
  it('resolves System on both operating system preferences', () => {
    expect(start({ 'verdell-appearance': 'system' }, true)).toBe('dark');
    expect(start({ 'verdell-appearance': 'system' }, false)).toBe('light');
  });
  it('still follows System with blocked or malformed storage', () => {
    expect(start({}, true, true)).toBe('dark');
    expect(start({ verdell_presentation_settings: '{broken' }, true)).toBe('dark');
  });
});

function luminance(hex: string) {
  const rgb = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4);
  return rgb[0] * .2126 + rgb[1] * .7152 + rgb[2] * .0722;
}
for (const [theme, selector] of [['light', ':root {'], ['dark', ':root[data-appearance=dark] {']]) {
  it(`${theme}: semantic text and state pairs meet WCAG AA`, () => {
    const block = css.split(selector)[1].split('}')[0];
    const tokens = Object.fromEntries([...block.matchAll(/--v-([\w-]+):\s*(#[\da-f]{6});/g)].map(m => [m[1], m[2]]));
    for (const [fg, bg] of [['text', 'surface'], ['muted', 'surface'], ['muted', 'app'], ['quiet', 'elevated'],
      ['on-accent', 'accent'], ['accent', 'selected'], ['needs', 'needs-soft'], ['success', 'evidence'], ['accent-secondary', 'success-soft'], ['secondary-text', 'secondary']]) {
      const [low, high] = [luminance(tokens[fg]), luminance(tokens[bg])].sort((a, b) => a - b);
      expect((high + .05) / (low + .05), `${fg} on ${bg}`).toBeGreaterThanOrEqual(4.5);
    }
  });
}

for (const kind of ['logo', 'symbol']) {
  it(`${kind}: both colorways share approved paths with no embedded pixels or fonts`, () => {
    const light = readFileSync(`public/brand/verdell-${kind}-light.svg`, 'utf8');
    const dark = readFileSync(`public/brand/verdell-${kind}-dark.svg`, 'utf8');
    expect(light.replace(/#[a-f0-9]{6}/g, 'COLOR')).toBe(dark.replace(/#[a-f0-9]{6}/g, 'COLOR'));
    expect(light).not.toMatch(/<(image|text|rect)\b/);
    expect(dark).toContain('#a3d3c1');
    expect(dark).toContain('#d4df83');
  });
}
