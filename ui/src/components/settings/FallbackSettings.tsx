import { useEffect, useState } from 'react';
import { verdellApi, type FallbackPreferences, type FallbackView } from '../../lib/api';

const MODES: { id: FallbackPreferences['mode']; label: string }[] = [
  { id: 'auto', label: 'Continue automatically' }, { id: 'ask', label: 'Ask me first' }, { id: 'off', label: 'Never switch' },
];
const title = (name: string) => name.charAt(0).toUpperCase() + name.slice(1);

/** When a provider is unavailable: a few settings and standing rules, set here or in words anywhere. No provider matrix. */
export function FallbackSettings() {
  const [view, setView] = useState<FallbackView | null>(null);
  const [words, setWords] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    // A settings page without this service still renders; the panel just stays quiet.
    Promise.resolve().then(() => verdellApi.fallback()).then(v => alive && v && setView(v)).catch(() => undefined);
    return () => { alive = false; };
  }, []);

  const put = (patch: Parameters<typeof verdellApi.putFallback>[0]) => verdellApi.putFallback(patch)
    .then(v => { setView(v); setNote(v.said || ''); setError(''); if (patch.text) setWords(''); })
    .catch(e => setError(String(e?.message || e)));
  if (!view) return null;
  const p = view.preferences;

  return <section className="verdell-style" aria-label="Automatic fallback">
    <header>
      <span className="eyebrow">AUTOMATIC FALLBACK</span>
      <p>When a provider is out of usage, down or signed out, Verdell keeps the work moving on another configured model
        that can do it. It never quietly moves hard work to a weaker model, and a model you name yourself is only
        swapped with your say-so.</p>
    </header>
    <div className="style-row" role="radiogroup" aria-label="When a provider is unavailable">
      <span>When a provider is unavailable</span>
      <div>{MODES.map(m => <button key={m.id} role="radio" aria-checked={p.mode === m.id} onClick={() => void put({ mode: m.id })}>{m.label}</button>)}</div>
    </div>
    <div className="style-attention">
      <label><input type="checkbox" checked={p.ask_costlier} onChange={e => void put({ ask_costlier: e.target.checked })} />
        <span><b>Ask before a costlier fallback</b><small>For example moving from a subscription to a pay-per-use API.</small></span></label>
      <label><input type="checkbox" checked={p.allow_openrouter} onChange={e => void put({ allow_openrouter: e.target.checked })} />
        <span><b>Allow OpenRouter as a fallback</b></span></label>
    </div>
    {(p.rules.length > 0 || p.never.length > 0) && <ul className="fallback-rules">
      {p.rules.map(r => <li key={r.when}>If {title(r.when)} is unavailable → {title(r.use)}
        <button className="lab-quiet" aria-label={`Remove rule for ${r.when}`} onClick={() => void put({ rules: p.rules.filter(x => x.when !== r.when) })}>Remove</button></li>)}
      {p.never.map(n => <li key={n}>Never fall back to {title(n)}
        <button className="lab-quiet" aria-label={`Remove ${n}`} onClick={() => void put({ never: p.never.filter(x => x !== n) })}>Remove</button></li>)}
    </ul>}
    <label className="style-words">In your words
      <textarea value={words} maxLength={400} rows={2} placeholder="If Claude is unavailable, just use Codex. Never fall back to Grok."
        onChange={e => setWords(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && words.trim()) { e.preventDefault(); void put({ text: words }); } }} />
    </label>
    {note && <p className="style-note" role="status">{note}</p>}
    {view.health.length > 0 && <details className="style-more"><summary>Unavailable right now</summary><ul>
      {view.health.map(h => <li key={`${h.account}:${h.model}`}>{h.summary || `${h.account} · ${h.state}`}
        <small> · until {new Date(h.until * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</small></li>)}
    </ul></details>}
    {error && <p className="style-error" role="alert">{error}</p>}
  </section>;
}
