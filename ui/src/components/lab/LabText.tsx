import { Fragment, ReactNode } from 'react';

/** Enough Markdown for an engineer's reply: paragraphs, lists, fenced code, `code` and **bold**.
 *  Built from React elements, never from HTML, so nothing a model writes can become markup. */
export function LabText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  // Images a model writes into its reply cannot load here; the evidence it filed is shown beside the reply.
  const parts = text.replace(/!\[[^\]]*\]\([^)]*\)\n?/g, '').split(/```/);
  parts.forEach((part, index) => {
    if (index % 2 === 1) {
      const body = part.replace(/^[\w+-]*\n/, '');
      blocks.push(<pre key={`c${index}`} className="lab-code"><code>{body.replace(/\n$/, '')}</code></pre>);
      return;
    }
    part.split(/\n{2,}/).forEach((chunk, n) => {
      const lines = chunk.split('\n').filter(l => l.trim());
      // A paragraph may mix prose and a list ("Verified:" then bullets): each run renders as what it is.
      const runs: { list: boolean; lines: string[] }[] = [];
      lines.forEach(line => {
        const list = /^\s*([-*]|\d+[.)])\s+/.test(line);
        const last = runs[runs.length - 1];
        if (last && last.list === list) last.lines.push(line); else runs.push({ list, lines: [line] });
      });
      runs.forEach((run, r) => {
        const key = `${index}-${n}-${r}`;
        if (run.list) {
          const ordered = /^\s*\d/.test(run.lines[0]);
          const items = run.lines.map((l, i) => <li key={i}>{inline(l.replace(/^\s*([-*]|\d+[.)])\s+/, ''))}</li>);
          blocks.push(ordered ? <ol key={key}>{items}</ol> : <ul key={key}>{items}</ul>);
          return;
        }
        if (/^#{1,4}\s/.test(run.lines[0]) && run.lines.length === 1) {
          blocks.push(<p key={key} className="lab-heading">{inline(run.lines[0].replace(/^#+\s*/, ''))}</p>);
          return;
        }
        blocks.push(<p key={key}>{run.lines.map((l, i) => <Fragment key={i}>{i > 0 && <br />}{inline(l)}</Fragment>)}</p>);
      });
    });
  });
  return <div className="lab-text">{blocks}</div>;
}

/** One line of text with `code` and **bold**, for short model-written strings such as plan steps. */
export function LabInline({ text }: { text: string }) {
  return <>{inline(text)}</>;
}

function inline(line: string): ReactNode[] {
  const out: ReactNode[] = [];
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(line))) {
    if (match.index > last) out.push(line.slice(last, match.index));
    const token = match[0];
    out.push(token.startsWith('`')
      ? <code key={match.index}>{token.slice(1, -1)}</code>
      : <b key={match.index}>{token.slice(2, -2)}</b>);
    last = match.index + token.length;
  }
  if (last < line.length) out.push(line.slice(last));
  return out;
}
