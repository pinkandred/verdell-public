/**
 * Project materials in the UI: attaching, showing, picking and browsing the files a project holds.
 * Shared by every working system (LAB, the Collective). Everything goes through the materials API,
 * so the same records serve any client; nothing here knows a filesystem path.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Archive, Box, Download, File, FileCode, FileText, Film, Globe, Image as ImageIcon, Music, Paperclip, Search, Table, X } from 'lucide-react';
import { verdellApi, type Material, type MaterialFamily, type MaterialRef } from '../../lib/api';
import './materials.css';

const ICON: Record<MaterialFamily, typeof File> = {
  image: ImageIcon, video: Film, audio: Music, document: FileText, web: Globe, archive: Archive, model: Box,
  code: FileCode, data: Table, text: FileText, binary: File,
};

const ROLE_WORD: Record<string, string> = {
  reference: 'reference', source: 'source', deliverable: 'deliverable', evidence: 'evidence', generated: 'made',
  working: 'draft', asset: 'project asset',
};

export function MaterialIcon({ family, size = 14 }: { family: MaterialFamily; size?: number }) {
  const Icon = ICON[family] || File;
  return <Icon size={size} aria-hidden="true" />;
}

function when(at: number): string {
  const days = Math.floor((Date.now() / 1000 - at) / 86400);
  if (days <= 0) return 'today';
  if (days === 1) return 'yesterday';
  if (days < 7) return `${days} days ago`;
  return new Date(at * 1000).toLocaleDateString();
}

function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** One material, small: a thumbnail for images, an icon otherwise; opens and downloads. */
export function MaterialChip({ material, onRemove, pending }: { material: MaterialRef | { name: string; family?: MaterialFamily }; onRemove?: () => void; pending?: boolean }) {
  const real = 'urls' in material ? material : null;
  const family = (material.family || 'binary') as MaterialFamily;
  return <span className="material-chip" data-family={family} data-pending={pending || undefined}>
    {real && family === 'image'
      ? <img src={verdellApi.materialUrl(real)} alt="" loading="lazy" />
      : <MaterialIcon family={family} />}
    {real ? <a href={verdellApi.materialUrl(real)} target="_blank" rel="noreferrer" aria-label={`Open ${material.name}`} title={`Open ${material.name}`}>{material.name}</a>
      : <span>{material.name}{pending ? '…' : ''}</span>}
    {real && !onRemove && <a className="material-download" href={verdellApi.materialUrl(real, true)} aria-label={`Download ${material.name}`}><Download size={12} /></a>}
    {onRemove && <button aria-label={`Remove ${material.name}`} onClick={onRemove}><X size={12} /></button>}
  </span>;
}

export type Attachment = { key: string; name: string; family?: MaterialFamily; material?: Material; error?: string };

/** What is attached to the next message. Files are filed as project materials as soon as they arrive,
 *  so sending only names them (and a phone does the same with the same API). */
export function useAttachments(projectId: string, system: string, onError: (e: unknown) => void) {
  const [items, setItems] = useState<Attachment[]>([]);
  const counter = useRef(0);
  useEffect(() => { setItems([]); }, [projectId]);
  const addFiles = useCallback((files: File[]) => {
    for (const file of files) {
      const key = `f${counter.current++}`;
      const name = file.name || `pasted-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.png`;
      setItems(list => [...list, { key, name }]);
      verdellApi.addMaterial(projectId, file, name, { system })
        .then(material => setItems(list => list.map(i => i.key === key ? { ...i, material, family: material.family } : i)))
        .catch(e => { setItems(list => list.filter(i => i.key !== key)); onError(e); });
    }
  }, [projectId, system, onError]);
  const addMaterial = useCallback((material: Material) => {
    setItems(list => list.some(i => i.material?.id === material.id) ? list
      : [...list, { key: material.id, name: material.name, family: material.family, material }]);
  }, []);
  const remove = useCallback((key: string) => setItems(list => list.filter(i => i.key !== key)), []);
  const clear = useCallback(() => setItems([]), []);
  const ready = items.filter(i => i.material).map(i => i.material!.id);
  const uploading = items.some(i => !i.material);
  return { items, addFiles, addMaterial, remove, clear, ready, uploading };
}

export function AttachTray({ items, onRemove }: { items: Attachment[]; onRemove: (key: string) => void }) {
  if (!items.length) return null;
  return <div className="attach-tray" aria-label="Attached">
    {items.map(i => <MaterialChip key={i.key} material={i.material || { name: i.name, family: i.family }} pending={!i.material} onRemove={() => onRemove(i.key)} />)}
  </div>;
}

/** Attach from the computer or from what the project already holds. */
export function AttachControls({ projectId, onFiles, onPick, onError }: { projectId: string; onFiles: (files: File[]) => void; onPick: (m: Material) => void; onError: (e: unknown) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [picking, setPicking] = useState(false);
  return <span className="attach-controls">
    <button className="lab-quiet" aria-label="Attach a file" title="Attach a file (or drop it, or paste an image)" onClick={() => input.current?.click()}><Paperclip size={14} /></button>
    <button className="lab-quiet" onClick={() => setPicking(p => !p)} aria-expanded={picking}>From the project…</button>
    <input ref={input} type="file" multiple hidden onChange={e => { const picked = Array.from(e.target.files || []); e.target.value = ''; onFiles(picked); }} />
    {picking && <MaterialPicker projectId={projectId} onError={onError} onClose={() => setPicking(false)} onPick={m => { onPick(m); setPicking(false); }} />}
  </span>;
}

export function MaterialPicker({ projectId, onPick, onClose, onError }: { projectId: string; onPick: (m: Material) => void; onClose: () => void; onError: (e: unknown) => void }) {
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<Material[] | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      verdellApi.materials(projectId, { q: query, limit: 12 }, controller.signal).then(r => setFound(r.materials)).catch(e => { if (!controller.signal.aborted) onError(e); });
    }, query ? 200 : 0);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [projectId, query]); // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="material-picker" role="dialog" aria-label="Attach from the project">
    <label className="material-search"><Search size={13} aria-hidden="true" />
      <input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Find a file: “the jump reference”, “pdf”…" aria-label="Find a project material"
        onKeyDown={e => { if (e.key === 'Escape') onClose(); }} /></label>
    {found === null ? <p className="material-empty">…</p> : found.length === 0 ? <p className="material-empty">Nothing matches.</p>
      : <ul>{found.map(m => <li key={m.id}><button onClick={() => onPick(m)}>
        {m.family === 'image' ? <img src={verdellApi.materialUrl(m)} alt="" loading="lazy" /> : <MaterialIcon family={m.family} size={16} />}
        <span><b>{m.name}</b><small>{ROLE_WORD[m.role] || m.role} · {m.by.name} · {when(m.created_at)}</small></span></button></li>)}</ul>}
  </div>;
}

const FILTERS: { label: string; role?: string }[] = [
  { label: 'All' }, { label: 'References', role: 'reference' }, { label: 'Sources', role: 'source' },
  { label: 'Made', role: 'generated' }, { label: 'Evidence', role: 'evidence' }, { label: 'Assets', role: 'asset' },
];

/** The deliberate place to browse what a project holds. Normal use happens in the conversation. */
export function MaterialsPanel({ projectId, onAttach, onError, refreshKey }: { projectId: string; onAttach?: (m: Material) => void; onError: (e: unknown) => void; refreshKey?: unknown }) {
  const [role, setRole] = useState('');
  const [query, setQuery] = useState('');
  const [list, setList] = useState<Material[] | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    verdellApi.materials(projectId, { role, q: query, limit: 100 }, controller.signal).then(r => setList(r.materials)).catch(e => { if (!controller.signal.aborted) onError(e); });
    return () => controller.abort();
  }, [projectId, role, query, refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="materials-panel">
    <span className="eyebrow">PROJECT MATERIALS</span>
    <h2>What this project holds</h2>
    <p className="materials-lede">Everything brought in or made, in either system: references, sources, evidence, assets. Attach one to a message, or drop new files into the conversation.</p>
    <div className="materials-filters" role="group" aria-label="Show">
      {FILTERS.map(f => <button key={f.label} aria-pressed={(f.role || '') === role} onClick={() => setRole(f.role || '')}>{f.label}</button>)}
    </div>
    <label className="material-search"><Search size={13} aria-hidden="true" /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="Find…" aria-label="Find a project material" /></label>
    {list === null ? null : list.length === 0 ? <p className="material-empty">Nothing here yet.</p>
      : <ul className="materials-list">{list.map(m => <li key={m.id} data-state={m.state}>
        <a className="materials-thumb" href={verdellApi.materialUrl(m)} target="_blank" rel="noreferrer" aria-label={`Open ${m.name}`}>
          {m.family === 'image' ? <img src={verdellApi.materialUrl(m)} alt="" loading="lazy" /> : <MaterialIcon family={m.family} size={20} />}</a>
        <span className="materials-meta"><b>{m.name}</b>
          <small>{ROLE_WORD[m.role] || m.role}{m.state !== 'current' ? ` · ${m.state}` : ''} · {m.by.name} · {when(m.created_at)} · {size(m.size)}</small>
          {m.note && <small className="materials-note">{m.note}</small>}
          {m.detected.mismatch && <small className="materials-warn">{m.detected.mismatch}</small>}</span>
        <span className="materials-actions">
          {onAttach && m.state !== 'superseded' && <button onClick={() => onAttach(m)}>Attach</button>}
          <a href={verdellApi.materialUrl(m, true)} aria-label={`Download ${m.name}`}><Download size={13} /></a>
        </span></li>)}</ul>}
  </div>;
}
