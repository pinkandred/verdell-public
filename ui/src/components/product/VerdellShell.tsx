import { useEffect, useState } from 'react';
import { ProductShell } from './ProductShell';
import { LabShell, type System } from '../lab/LabShell';
import { HomeView } from '../home/HomeView';

/** Verdell's two working systems in one application, with Home above them. COLLECTIVE is creative orchestration; LAB
 *  is software and systems. They share the daemon, providers and project knowledge; each keeps its own surface. Home
 *  is where Verdell opens: what matters now across every project. */
export function VerdellShell() {
  const [system, setSystem] = useState<System>(() => {
    try { return localStorage.getItem('verdell-system') === 'LAB' ? 'LAB' : 'COLLECTIVE'; } catch { return 'COLLECTIVE'; }
  });
  const [home, setHome] = useState(true);
  useEffect(() => { try { localStorage.setItem('verdell-system', system); } catch { /* private window */ } }, [system]);
  /** Take the project across: the other system opens on the same project, with the same memory and history. */
  const move = (target: System, projectId: string) => {
    try { localStorage.setItem(target === 'LAB' ? 'verdell-lab-project' : 'verdell-product-project', projectId); } catch { /* private window */ }
    setSystem(target);
    setHome(false);
  };
  const choose = (target: System) => { setSystem(target); setHome(false); };
  if (home) return <HomeView onOpen={(s, projectId) => move(s === 'lab' ? 'LAB' : 'COLLECTIVE', projectId)} onSystem={choose} />;
  return system === 'LAB'
    ? <LabShell system={system} onSystem={choose} onMove={move} onHome={() => setHome(true)} />
    : <ProductShell system={system} onSystem={choose} onMove={move} onHome={() => setHome(true)} />;
}
