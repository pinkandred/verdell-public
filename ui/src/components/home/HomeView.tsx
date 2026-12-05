import { useCallback, useEffect, useState } from 'react';
import { ArrowRight, CornerDownLeft, RotateCcw } from 'lucide-react';
import { Brand } from '../layout/Brand';
import { ThemeControl } from '../layout/ThemeControl';
import {
  verdellApi, VerdellApiError, type HomeNeed, type HomeProject, type HomeReply, type HomeResume, type HomeSystem,
  type HomeView as HomeData,
} from '../../lib/api';
import { useBackend } from '../../hooks/useBackend';
import { ScheduledWorkList } from '../lab/LabShell';

const MOMENTUM_WORD: Record<HomeProject['momentum'], string> = {
  needs_you: 'Needs you', active: 'In progress', recent: 'Recently', quiet: 'Quiet',
};

/** Verdell Home: what matters now across projects. Not a dashboard: one next thing, then what needs Chris, what is
 *  already moving, the projects in a line each, and what changed since he was last here. */
export function HomeView({ onOpen, onSystem }: {
  onOpen: (system: HomeSystem, projectId: string) => void;
  onSystem: (system: 'COLLECTIVE' | 'LAB') => void;
}) {
  const backend = useBackend();
  const [view, setView] = useState<HomeData | null>(null);
  const [error, setError] = useState('');
  const [text, setText] = useState('');
  const [reply, setReply] = useState<HomeReply | null>(null);
  const [resume, setResume] = useState<HomeResume | null>(null);
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState('');

  const fail = useCallback((e: unknown) => {
    if (e instanceof VerdellApiError) { backend.reportFailure(e); setError(e.humanMessage); return; }
    setError(e instanceof Error ? e.message : String(e));
  }, [backend]);
  const load = useCallback(async (visit: boolean) => {
    try { setView(await verdellApi.home(visit)); } catch (e) { fail(e); }
  }, [fail]);
  useEffect(() => { void load(true); }, [load]);
  useEffect(() => {
    const timer = window.setInterval(() => { void load(false); }, 15000);
    return () => window.clearInterval(timer);
  }, [load]);

  const say = async (words = text) => {
    if (!words.trim()) return;
    setBusy(true); setError(''); setResume(null);
    try {
      const answer = await verdellApi.homeSay(words);
      setText('');
      if (answer.kind === 'open' && answer.project && answer.system) { onOpen(answer.system, answer.project.id); return; }
      if (answer.kind === 'work' && answer.project && answer.system) { onOpen(answer.system, answer.project.id); return; }
      setAsked(answer.kind === 'ask' ? words : '');
      setReply(answer);
    } catch (e) { fail(e); } finally { setBusy(false); }
  };
  const resumeMe = async () => {
    setError(''); setReply(null);
    try { setResume(await verdellApi.homeResume()); } catch (e) { fail(e); }
  };
  const answer = async (need: HomeNeed, response: string) => {
    if (need.answer.via === 'open') { onOpen(need.system, need.project.id); return; }
    try { await verdellApi.homeAnswer(need.id, response); await load(false); } catch (e) { fail(e); }
  };

  const now = view?.now;
  // The Now item is shown once, as Now; Needs You lists the rest.
  const needs = view ? view.needs_you.filter(n => n.id !== now?.item_id) : [];
  const nowNeed = view?.needs_you.find(n => now?.item_id && n.id === now.item_id);
  return <div className="lab-shell home-shell" data-system="home">
    <header className="lab-header">
      <div className="lab-brand"><Brand />
        <div className="system-switch" role="tablist" aria-label="Where to work">
          <span className="system-switch-label" aria-hidden="true">MODE</span>
          <button role="tab" aria-selected="true">HOME</button>
          <button role="tab" aria-selected="false" onClick={() => onSystem('COLLECTIVE')}>COLLECTIVE</button>
          <button role="tab" aria-selected="false" onClick={() => onSystem('LAB')}>LAB</button>
        </div>
      </div>
      <div className="lab-title"><b>Now</b></div>
      <div className="lab-header-actions"><ThemeControl /></div>
    </header>
    <main className="home">
      {error && <div role="alert" className="lab-error">{error}<button aria-label="Dismiss" onClick={() => setError('')}>×</button></div>}
      {view && now && <>
        <section className="home-now" aria-label="Now">
          <span className="eyebrow">NOW</span>
          {now.action ? <>
            <h1>{now.action}</h1>
            <p>{now.why} <span className="home-where">{now.project?.name}</span></p>
            {(now.can_wait || 0) > 0 && <p className="home-wait">Everything else can wait.</p>}
            <div className="lab-actions">
              {nowNeed && nowNeed.answer.via !== 'open' && nowNeed.choices.map(c => <button key={c.response}
                className={c.primary ? 'lab-primary' : ''} onClick={() => void answer(nowNeed, c.response)}>{c.label}</button>)}
              {now.project && now.system && <button className={nowNeed && nowNeed.answer.via !== 'open' ? 'lab-quiet' : 'lab-primary'}
                onClick={() => onOpen(now.system!, now.project!.id)}>Open {now.project.name} <ArrowRight size={13} /></button>}
              <button className="lab-quiet" onClick={() => void resumeMe()}><RotateCcw size={13} /> Resume me</button>
            </div>
          </> : <>
            <h1>{now.none}</h1>
            {now.resume && <p>{now.resume.line}.</p>}
            <div className="lab-actions">
              {now.resume && <button className="lab-primary" onClick={() => void resumeMe()}><RotateCcw size={13} /> Resume me</button>}
            </div>
          </>}
          {resume && <div className="home-reply" role="status">
            {resume.lines.map(l => <p key={l}>{l}</p>)}
            {resume.project && resume.system && <button className="lab-quiet" onClick={() => onOpen(resume.system!, resume.project!.id)}>
              Go to {resume.project.name} <ArrowRight size={13} /></button>}
          </div>}
        </section>

        <form className="home-say" onSubmit={e => { e.preventDefault(); void say(); }}>
          <input value={text} onChange={e => setText(e.target.value)} placeholder="Tell Verdell what you want…"
            aria-label="Tell Verdell what you want" disabled={busy} maxLength={4000} />
          <button type="submit" className="lab-quiet" disabled={busy || !text.trim()} aria-label="Send"><CornerDownLeft size={14} /></button>
        </form>
        {reply && <div className="home-reply" role="status">
          {reply.reply.split('\n').map((l, i) => <p key={i}>{l}</p>)}
          {reply.kind === 'ask' && <div className="lab-actions">{(reply.choices || []).map(c =>
            <button key={c.id} onClick={() => void say(`${asked} (in ${c.name})`)}>{c.name}</button>)}</div>}
          {reply.project && reply.system && reply.kind !== 'ask' && <button className="lab-quiet" onClick={() => onOpen(reply.system!, reply.project!.id)}>
            Go to {reply.project.name} <ArrowRight size={13} /></button>}
        </div>}

        {(needs.length > 0 || view.in_motion.length > 0) && <div className="home-pair">
          {needs.length > 0 && <section className="home-needs" aria-label="Needs you">
            <span className="eyebrow">NEEDS YOU</span>
            {needs.map(need => <article key={need.id} className="home-need">
              <small>{need.project.name}</small><b>{need.question}</b>
              <div className="lab-actions">
                {need.answer.via === 'open' || !need.choices.length
                  ? <button onClick={() => void answer(need, '')}>Open <ArrowRight size={12} /></button>
                  : need.choices.map(c => <button key={c.response} className={c.primary ? 'lab-primary' : ''}
                    onClick={() => void answer(need, c.response)}>{c.label}</button>)}
              </div>
            </article>)}
            {view.needs_you_more > 0 && <small className="home-more">{view.needs_you_more} more can wait.</small>}
          </section>}
          {view.in_motion.length > 0 && <section className="home-motion" aria-label="In motion">
            <span className="eyebrow">IN MOTION</span>
            <ul>{view.in_motion.map((m, i) => <li key={`${m.project.id}-${m.turn_id || m.execution_id || i}`}>
              <button className="home-link" onClick={() => onOpen(m.system, m.project.id)}>
                <small>{m.project.name}</small><span>{m.what}</span><em>{m.state}</em></button></li>)}</ul>
          </section>}
        </div>}

        <section className="home-projects" aria-label="Projects">
          <span className="eyebrow">PROJECTS</span>
          <ul>{view.projects.map(p => <li key={p.id} data-momentum={p.momentum}>
            <button className="home-link" onClick={() => onOpen(p.system, p.id)}>
              <b>{p.name}</b>
              {p.about && <span>{p.about}</span>}
              <small>{p.needs_you.count ? `Needs you: ${p.needs_you.first}` : p.happening ? `Now: ${p.happening}`
                : p.next ? `Next: ${p.next.replace(/^Pick up: /, '')}` : MOMENTUM_WORD[p.momentum]}</small>
            </button></li>)}</ul>
          {view.quiet > 0 && <small className="home-more">{view.quiet} quiet project{view.quiet === 1 ? '' : 's'} not shown.</small>}
        </section>

        {(view.scheduled || 0) > 0 && <details className="home-scheduled"><summary className="eyebrow">SCHEDULED · {view.scheduled}</summary>
          <ScheduledWorkList refreshKey={view} onChange={fn => void fn().then(() => load(false)).catch(fail)} />
        </details>}

        {view.recently.length > 0 && <section className="home-recent" aria-label="Recently">
          <span className="eyebrow">RECENTLY</span>
          <ul>{view.recently.map(r => <li key={r.id}><small>{r.project.name} · {r.when}</small><span>{r.summary}</span></li>)}</ul>
        </section>}
      </>}
    </main>
  </div>;
}
