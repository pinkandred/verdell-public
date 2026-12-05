import React, { useEffect, useState } from 'react';
import { verdellApi } from '../../lib/api';

export interface SubscriptionRow {
  subscription: string;
  name: string;
  left_percent: number | null;
  resets_at: number | null;
  verdell_percent: number;
  verdell_share_percent: number;
  members: { name: string; percent: number; tokens: number }[];
}

export interface UsageView {
  subscriptions: SubscriptionRow[];
  job_share_percent: number;
}

const day = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString(undefined, { weekday: 'short', hour: 'numeric', minute: '2-digit' });

/** What is left of each signed-in subscription this week, and how much of it Verdell took. */
export const SubscriptionUsage: React.FC<{ load?: () => Promise<UsageView> }> = ({ load }) => {
  const [view, setView] = useState<UsageView | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let live = true;
    // Started inside a promise: a usage reading that cannot be asked for must never take the screen down.
    Promise.resolve()
      .then(() => (load ? load() : verdellApi.usage()))
      .then((found) => live && (Array.isArray(found?.subscriptions) ? setView(found) : setFailed(true)))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [load]);

  return (
    <div className="space-y-3 pt-2 border-t border-verdell-chocolate/15">
      <h3 className="font-display text-base font-bold text-verdell-chocolate">Subscriptions this week</h3>
      {failed && <p className="font-serif italic text-xs text-verdell-chocolate/75">Usage could not be read.</p>}
      {view && (
        <>
          <p className="font-serif italic text-xs text-verdell-chocolate/75">
            One job may use {view.job_share_percent}% of a week. Reaching a share pauses the job and asks you.
          </p>
          <div className="grid grid-cols-3 gap-3">
            {view.subscriptions.map((row) => (
              <div key={row.subscription} className="p-3.5 rounded-xl border border-verdell-chocolate/20 bg-white/40 space-y-1">
                <span className="text-[9.5px] font-bold text-verdell-coral uppercase block">{row.name}</span>
                <div className="font-mono text-base font-bold text-verdell-chocolate">
                  {row.left_percent === null ? 'Not read yet' : `${row.left_percent}% left`}
                </div>
                {row.resets_at !== null && (
                  <span className="text-[10px] text-verdell-chocolate/60 block">Resets {day(row.resets_at)}</span>
                )}
                <span className="text-[10px] text-verdell-chocolate/60 block">
                  Verdell used {row.verdell_percent}% of its {row.verdell_share_percent}%
                </span>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
};
