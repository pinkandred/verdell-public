/** Council as one continuing conversation: Chris's questions and the Collective's answers
 *  in the order they were spoken, with the composer always at the bottom.
 *
 *  The transcript is the daemon's own Council record. Each thing Chris says convenes a
 *  round that carries the previous one forward (`previous_session_id`), so the thread is
 *  those rounds read oldest first. Nothing here convenes a Council on its own. */
import { KeyboardEvent, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowRight, Check, Copy } from 'lucide-react';
import { CouncilRecord, ProductMember } from '../../lib/api';
import { usePresentation } from '../../services/presentation';
import { LabText } from '../lab/LabText';

/** Close enough to the bottom that new messages should keep the view there. */
const PINNED_SLACK = 80;
/** A round still "considering" after this long was orphaned (the daemon stopped mid-round) and must not hold the composer. */
const ROUND_STALE_SECONDS = 30 * 60;

export interface CouncilLine {
  id: string;
  speaker: string;
  role: string;
  kind: 'chris' | 'member' | 'chair' | 'absent';
  body: string;
}

/** The rounds, oldest first, as the lines of a conversation. */
export function councilLines(councils: CouncilRecord[], members: ProductMember[]): CouncilLine[] {
  const roles = new Map(members.map(m => [m.name, m.role]));
  return [...councils].sort((a, b) => a.created_at - b.created_at).flatMap(round => [
    { id: `${round.id}:question`, speaker: 'Chris', role: '', kind: 'chris' as const, body: round.question },
    ...round.messages.map(m => {
      const kind: CouncilLine['kind'] = m.kind === 'recommendation' ? 'chair' : m.kind === 'absent' ? 'absent' : 'member';
      return { id: m.id, speaker: m.speaker, kind, body: m.body,
        role: kind === 'chair' ? 'Chair · recommendation' : roles.get(m.speaker) || 'Collective' };
    }),
  ]);
}

/** Plain text of the conversation, the way a person would paste it. */
export function transcriptText(lines: CouncilLine[]): string {
  return lines.map(l => `${l.speaker}${l.role ? ` (${l.role})` : ''}:\n${l.body}`).join('\n\n');
}

async function copyText(text: string) {
  try { await navigator.clipboard.writeText(text); return; }
  catch { /* Fall through: some shells refuse the async clipboard. */ }
  const area = document.createElement('textarea');
  area.value = text; area.setAttribute('readonly', ''); area.style.position = 'fixed'; area.style.opacity = '0';
  document.body.appendChild(area); area.select();
  try { document.execCommand('copy'); } finally { area.remove(); }
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(timer);
  }, [copied]);
  return <button type="button" className="council-copy" aria-label={label} title={label}
    onClick={() => void copyText(text).then(() => setCopied(true))}>
    {copied ? <Check size={13} /> : <Copy size={13} />}<span>{copied ? 'Copied' : 'Copy'}</span>
  </button>;
}

export function CouncilThread({ councils, members, blocked, onSend }: {
  councils: CouncilRecord[];
  members: ProductMember[];
  /** Why nothing can be sent to the Council right now, or '' when it can. */
  blocked: string;
  /** Resolves once the round exists; rejects when it could not be convened. */
  onSend: (text: string) => Promise<void>;
}) {
  const { t } = usePresentation();
  const [text, setText] = useState('');
  const [pending, setPending] = useState('');
  const [unseen, setUnseen] = useState(false);
  const threadRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const pinned = useRef(true);
  const lines = councilLines(councils, members);
  const considering = councils.find(c => c.status === 'considering' && Date.now() / 1000 - c.created_at < ROUND_STALE_SECONDS);
  // The round the send just convened may arrive a render before the send settles; show those words once.
  const echoed = Boolean(pending) && considering?.question === pending;
  const answered = new Set(considering?.messages.map(m => m.speaker));
  const waitingOn = considering ? considering.participants.map(p => p.name).filter((n): n is string => Boolean(n) && !answered.has(n!)) : [];
  // One round at a time: a follow-up sent mid-round would carry forward a recommendation that does not exist yet.
  const holdReason = blocked || (pending && !echoed ? 'Sending…' : considering ? t('council.answering') : '');
  const signature = `${lines.length}:${lines[lines.length - 1]?.body.length ?? 0}:${pending}:${waitingOn.length}`;

  const toBottom = () => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
    pinned.current = true; setUnseen(false);
  };
  useLayoutEffect(() => { toBottom(); }, []);
  useLayoutEffect(() => {
    if (pinned.current) toBottom();
    else setUnseen(true);
  }, [signature]);
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [text]);

  const send = () => {
    const question = text.trim();
    if (!question || holdReason) return;
    setText(''); setPending(question);
    pinned.current = true;
    inputRef.current?.focus();
    onSend(question)
      // Nothing is lost when the Council could not be convened: the words go back where they were typed.
      .catch(() => setText(current => current || question))
      .finally(() => { setPending(''); inputRef.current?.focus(); });
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); }
  };

  return <section className="council-view" aria-label={t('council.conversation')}>
    <div className="council-thread" ref={threadRef} data-testid="council-thread"
      onScroll={e => {
        const el = e.currentTarget;
        pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < PINNED_SLACK;
        if (pinned.current) setUnseen(false);
      }}>
      <header className="council-intro">
        <span className="eyebrow">COUNCIL</span>
        <h1>Make room for disagreement.</h1>
        <p>Bring a difficult question to the Collective. Keep talking below: each thing you say is another round, and the last one carries forward.</p>
        {lines.length > 0 && <CopyButton text={transcriptText(lines)} label="Copy conversation" />}
      </header>
      <ol className="council-messages" aria-label={t('council.messages')}>
        {lines.map(line => <li key={line.id} className="council-message" data-kind={line.kind}>
          <div className="council-speaker">
            <b>{line.speaker}</b>
            {line.role && <span>{line.role}</span>}
            <CopyButton text={line.body} label={`Copy ${line.speaker}'s message`} />
          </div>
          {line.kind === 'chris' ? <p>{line.body}</p> : <LabText text={line.body} />}
        </li>)}
        {pending && !echoed && <li className="council-message" data-kind="chris" data-pending="true">
          <div className="council-speaker"><b>Chris</b></div><p>{pending}</p>
        </li>}
      </ol>
      {(pending || considering) && <p role="status" className="council-responding">
        ● {waitingOn.length ? `${waitingOn.join(', ')} ${waitingOn.length === 1 ? 'is' : 'are'} responding…` : pending && !echoed ? t('council.convening') : 'Verdell is drawing the round together…'}
      </p>}
    </div>
    {unseen && <button type="button" className="council-jump" onClick={toBottom}>New messages ↓</button>}
    <form className="studio-composer council-composer" onSubmit={e => { e.preventDefault(); send(); }}>
      <div className="studio-composer-inner">
        <textarea ref={inputRef} rows={1} aria-label={t('council.message_label')} value={text}
          onChange={e => setText(e.target.value)} onKeyDown={onKeyDown}
          placeholder={blocked || 'What would benefit from several perspectives?'} />
        <button type="submit" className="composer-send" disabled={Boolean(holdReason) || !text.trim()} title={holdReason || 'Send (Enter)'}>
          <span>SEND</span><ArrowRight size={17} />
        </button>
      </div>
    </form>
  </section>;
}
