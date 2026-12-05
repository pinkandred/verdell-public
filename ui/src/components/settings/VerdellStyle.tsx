import { useEffect, useState } from 'react';
import { verdellApi, type InteractionView, type StyleDimension, type StyleValues } from '../../lib/api';

/** Few choices that matter; the rest in Chris's own words. One control for LAB, the Collective and (later) the phone. */
const SHOWN: { key: StyleDimension; label: string }[] = [
  { key: 'length', label: 'Length' }, { key: 'candor', label: 'Candor' }, { key: 'initiative', label: 'Initiative' },
];
const MORE: { key: StyleDimension; label: string }[] = [{ key: 'tone', label: 'Tone' }, { key: 'formality', label: 'Register' }];
const WORD: Record<string, string> = {
  concise: 'Concise', balanced: 'Balanced', detailed: 'Detailed', restrained: 'Restrained', warm: 'Warm', playful: 'Playful',
  casual: 'Casual', neutral: 'Neutral', formal: 'Formal', gentle: 'Gentle', direct: 'Direct', challenging: 'Challenging',
  reactive: 'When asked', proactive: 'Proactive',
};

export function VerdellStyle({ projectId = '', projectName = '' }: { projectId?: string; projectName?: string }) {
  const [view, setView] = useState<InteractionView | null>(null);
  const [scope, setScope] = useState<'all' | 'project'>('all');
  const [words, setWords] = useState('');
  const [error, setError] = useState('');
  const target = scope === 'project' ? projectId : '';

  useEffect(() => {
    let alive = true;
    verdellApi.interaction(target).then(v => { if (alive) { setView(v); setWords((scope === 'project' ? v.effective : v.global).instruction || ''); } })
      .catch(e => alive && setError(String(e?.message || e)));
    return () => { alive = false; };
  }, [target, scope]);

  const put = (patch: StyleValues & { preset?: string; clear?: string[] }) => verdellApi.putInteraction(patch, target)
    .then(v => { setView(v); setError(''); }).catch(e => setError(String(e?.message || e)));
  if (!view) return <section className="verdell-style" aria-label="Verdell style">{error && <p role="alert">{error}</p>}</section>;
  const values = scope === 'project' ? view.effective : view.global;
  const row = ({ key, label }: { key: StyleDimension; label: string }) =>
    <div className="style-row" key={key} role="radiogroup" aria-label={label}>
      <span>{label}{scope === 'project' && view.overridden.includes(key) && <small> · this project</small>}</span>
      <div>{view.dimensions[key].map(v => <button key={v} role="radio" aria-checked={values[key] === v}
        onClick={() => void put({ [key]: v })}>{WORD[v] || v}</button>)}</div>
    </div>;
  const preset = Object.entries(view.presets).find(([, p]) =>
    (Object.keys(p.values) as StyleDimension[]).every(k => p.values[k] === values[k]))?.[0];

  return <section className="verdell-style" aria-label="Verdell style">
    <header>
      <span className="eyebrow">VERDELL STYLE</span>
      <p>How Verdell talks with you. It never changes what is true, what is proven, or what Verdell may do. Collective members keep their own voices.</p>
      {projectId && <div className="style-scope" role="radiogroup" aria-label="Applies to">
        <button role="radio" aria-checked={scope === 'all'} onClick={() => setScope('all')}>All projects</button>
        <button role="radio" aria-checked={scope === 'project'} onClick={() => setScope('project')}>Only {projectName || 'this project'}</button>
        {scope === 'project' && view.overridden.length > 0 && <button className="style-reset" onClick={() =>
          void verdellApi.clearProjectInteraction(projectId).then(setView)}>Use the global style</button>}
      </div>}
    </header>
    <div className="style-presets" role="radiogroup" aria-label="Style">
      {Object.entries(view.presets).map(([id, p]) => <button key={id} role="radio" aria-checked={preset === id}
        onClick={() => void put({ preset: id })}>{p.label}</button>)}
    </div>
    {SHOWN.map(row)}
    <details className="style-more"><summary>Tone and register</summary>{MORE.map(row)}</details>
    <label className="style-words">In your words
      <textarea value={words} maxLength={400} rows={2} placeholder="Be concise, warm and direct. Push back when my idea is weak."
        onChange={e => setWords(e.target.value)} onBlur={() => words !== (values.instruction || '') && void put({ instruction: words })} />
    </label>
    <div className="style-attention">
      <span className="eyebrow">ATTENTION</span>
      <label><input type="checkbox" checked={!!values.adhd_mode} onChange={e => void put({ adhd_mode: e.target.checked })} />
        <span><b>ADHD-friendly mode</b><small>Shorter replies, one clear next step, and a quick “where you were” when you come back.</small></span></label>
    </div>
    {error && <p className="style-error" role="alert">{error}</p>}
  </section>;
}
