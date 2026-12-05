/**
 * What Verdell can do and where it may work, in Settings.
 *
 * Every row here is read from the runtime: capabilities are Hermes's own tool availability, connections
 * are MCP servers Hermes connects to, folders are the approved workspaces the runtime gate enforces,
 * and schedules are Hermes cron jobs. Nothing is a toggle for a thing that does not exist.
 */
import React, { useCallback, useEffect, useState } from 'react';
import { verdellApi, AgentSummary, CapabilityInfo, ConnectionsState, EnvironmentState, ProductSchedule, SeeingState } from '../../lib/api';
import { ScheduleList } from '../product/ProductShell';

export interface StudioControlsProps {
  agents: AgentSummary[];
  schedules: ProductSchedule[];
  onScheduleChange: (action: () => Promise<unknown>) => void;
  onError: (error: unknown) => void;
}

const card = 'p-3.5 rounded-xl border border-verdell-chocolate/20 bg-white/40 space-y-2';
const button = 'px-2.5 py-1 rounded-lg border border-verdell-chocolate/40 bg-white text-[11px] font-bold disabled:opacity-50';
const input = 'px-2 py-1.5 rounded-lg border border-verdell-chocolate/20 bg-white text-xs';

export const StudioControls: React.FC<StudioControlsProps> = ({ schedules, onScheduleChange, onError }) => {
  const [capabilities, setCapabilities] = useState<CapabilityInfo[]>([]);
  const [connections, setConnections] = useState<ConnectionsState | null>(null);
  const [environment, setEnvironment] = useState<EnvironmentState | null>(null);
  const [godotPath, setGodotPath] = useState('');
  const [folder, setFolder] = useState('');
  const [folderMode, setFolderMode] = useState<'read' | 'write'>('write');
  const [seeing, setSeeing] = useState<SeeingState | null>(null);
  const [image, setImage] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [caps, conn, env, sight] = await Promise.all([
        verdellApi.listCapabilities(), verdellApi.connections(), verdellApi.environment(),
        verdellApi.seeing().catch(() => null)]);
      setCapabilities(caps); setConnections(conn); setEnvironment(env); setSeeing(sight);
      setImage(env.image);
    } catch (error) { onError(error); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    try { await action(); await load(); } catch (error) { onError(error); } finally { setBusy(false); }
  };

  return (
    <div className="space-y-6">
      <section className="space-y-2" aria-labelledby="capabilities-heading">
        <h3 id="capabilities-heading" className="font-display text-base font-bold text-verdell-chocolate">What Verdell can do</h3>
        <p className="font-serif italic text-xs text-verdell-chocolate/75">
          Read live from the runtime. Just ask in conversation; nothing here needs to be switched on by hand.
        </p>
        <ul className="grid grid-cols-2 gap-1.5">
          {capabilities.map((cap) => (
            <li key={cap.name} data-testid={`capability-${cap.name}`} className="text-xs flex items-start gap-2">
              <span className={cap.available ? 'text-verdell-seafoam-dark' : 'text-verdell-chocolate/40'}>{cap.available ? '●' : '○'}</span>
              <span><b>{cap.description || cap.name}</b>{!cap.available && (cap as { detail?: string }).detail
                ? <span className="block text-[10px] text-verdell-chocolate/60">{(cap as { detail?: string }).detail}</span> : null}</span>
            </li>
          ))}
        </ul>
      </section>

      <section className="space-y-2" aria-labelledby="connections-heading">
        <h3 id="connections-heading" className="font-display text-base font-bold text-verdell-chocolate">Connections</h3>
        <p className="font-serif italic text-xs text-verdell-chocolate/75">
          Tools the Collective reaches through MCP. The runtime connects to them; Verdell decides who may use them.
        </p>
        {connections && !connections.mcp_available && (
          <p className="text-[11px] text-verdell-coral">The MCP client is not installed in this runtime.</p>
        )}
        {connections?.servers.map((server) => (
          <div key={server.name} className={card} data-testid={`connection-${server.name}`}>
            <div className="flex items-start justify-between gap-3">
              <div>
                <span className="font-sans font-bold text-sm block">{server.label}</span>
                {server.project_path && <span className="text-[11px] font-mono">{server.project_path}</span>}
                <span className="block text-[11px]">{server.status === 'connected' ? `Connected · ${server.tools} tools` : server.status}{server.error ? ` · ${server.error}` : ''}</span>
              </div>
              <div className="flex gap-1.5">
                {server.status !== 'connected' && <button className={button} disabled={busy} onClick={() => void run(() => verdellApi.reconnectConnections())}>Reconnect</button>}
                <button className={button} disabled={busy} onClick={() => void run(() => verdellApi.removeConnection(server.name))}>Remove</button>
              </div>
            </div>
          </div>
        ))}
        {!connections?.servers.some((s) => s.kind === 'godot') && (
          <div className={card}>
            <span className="font-sans font-bold text-sm block">Godot</span>
            <span className="font-serif italic text-[11px]">The Godot editor bridge. Open the project in Godot with the godot_mcp addon enabled.</span>
            <div className="flex gap-2">
              <input className={`${input} flex-1`} aria-label="Godot project folder" placeholder="/path/to/godot/project"
                value={godotPath} onChange={(e) => setGodotPath(e.target.value)} />
              <button className={button} disabled={busy || !godotPath.trim()}
                onClick={() => void run(() => verdellApi.addConnection({ kind: 'godot', project_path: godotPath.trim() }))}>Connect</button>
            </div>
          </div>
        )}
        <div className={card} data-testid="seeing">
          <span className="font-sans font-bold text-sm block">Seeing</span>
          <span className="font-serif italic text-[11px]">
            Members look at images with their own model when it accepts images. Otherwise the model chosen for
            “Looking at images” (Models) describes them, and members are told so.
          </span>
          {seeing && <span className="block text-[11px]">{seeing.vision_route.configured
            ? `Looking at images: ${seeing.vision_route.model || 'configured'}${seeing.vision_route.error ? ` · ${seeing.vision_route.error}` : ''}`
            : 'No model is chosen for looking at images.'}</span>}
          {seeing && <ul className="text-[11px]">{seeing.routes.filter((r) => r.model).map((r) => <li key={`${r.scope}-${r.scope_id}-${r.role}`}>
            {r.role || 'default'}{r.scope === 'project' ? ' (project)' : ''}: {r.model} — {r.sees ? 'sees images' : 'text only'}
          </li>)}</ul>}
        </div>
      </section>

      <section className="space-y-2" aria-labelledby="folders-heading">
        <h3 id="folders-heading" className="font-display text-base font-bold text-verdell-chocolate">Where Verdell may work</h3>
        <p className="font-serif italic text-xs text-verdell-chocolate/75">
          Each project has its own workspace. Folders here are approved for every piece of work; anything else is asked for
          under Needs You. Credentials are never readable. The terminal is not confined by folders — use a container
          environment for a hard boundary.
        </p>
        <ul className="space-y-1">
          {environment?.folders.map((row) => (
            <li key={row.path} className="flex items-center justify-between text-xs">
              <span className="font-mono">{row.path} <span className="text-verdell-chocolate/60">({row.mode === 'write' ? 'read & write' : 'read only'})</span></span>
              <button className={button} disabled={busy} onClick={() => void run(() => verdellApi.removeFolder(row.path))}>Remove</button>
            </li>
          ))}
        </ul>
        <div className="flex gap-2">
          <input className={`${input} flex-1`} aria-label="Folder to approve" placeholder="/home/you/Projects/something"
            value={folder} onChange={(e) => setFolder(e.target.value)} />
          <select className={input} aria-label="Folder access" value={folderMode} onChange={(e) => setFolderMode(e.target.value as 'read' | 'write')}>
            <option value="write">Read &amp; write</option>
            <option value="read">Read only</option>
          </select>
          <button className={button} disabled={busy || !folder.trim()}
            onClick={() => void run(async () => { await verdellApi.addFolder(folder.trim(), folderMode); setFolder(''); })}>Approve</button>
        </div>
        <div className={card}>
          <span className="font-sans font-bold text-sm block">Execution environment</span>
          <div className="flex gap-2 items-center text-xs">
            <label><input type="radio" name="exec-env" checked={environment?.backend !== 'docker'} disabled={busy}
              onChange={() => void run(() => verdellApi.setEnvironment({ backend: 'local' }))} /> This computer</label>
            <label><input type="radio" name="exec-env" checked={environment?.backend === 'docker'} disabled={busy || !image.trim()}
              onChange={() => void run(() => verdellApi.setEnvironment({ backend: 'docker', image: image.trim() }))} /> Container</label>
            <input className={`${input} flex-1`} aria-label="Container image" placeholder="container image, e.g. python:3.12"
              value={image} onChange={(e) => setImage(e.target.value)} />
          </div>
          <label className="text-xs flex items-center gap-2">Work pieces at once
            <input type="number" min={1} max={6} className={`${input} w-16`} value={environment?.max_parallel || 2} disabled={busy}
              onChange={(e) => void run(() => verdellApi.setEnvironment({ max_parallel: Number(e.target.value) }))} />
          </label>
        </div>
      </section>

      <section className="space-y-2" aria-labelledby="schedules-heading">
        <h3 id="schedules-heading" className="font-display text-base font-bold text-verdell-chocolate">Schedules</h3>
        <p className="font-serif italic text-xs text-verdell-chocolate/75">
          Created in conversation (“every Friday, summarize what changed”). They run while Verdell is open.
        </p>
        <div className="product-shell-lite"><ScheduleList schedules={schedules} busy={busy} onChange={onScheduleChange} /></div>
      </section>
    </div>
  );
};
