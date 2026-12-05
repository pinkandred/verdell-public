import React from 'react';
import { ProgressState } from '../../data/mockData';

interface ProgressBarProps {
  progress: ProgressState;
  onOpenActivity?: () => void;
}

export const ProgressBar: React.FC<ProgressBarProps> = ({ progress, onOpenActivity }) => {
  return (
    <div
      onClick={onOpenActivity}
      className="w-full max-w-2xl mt-4 mb-2 flex items-center justify-between cursor-pointer group select-none py-1"
      title="Click to view tool activity logs"
    >
      {/* Left Status Label */}
      <div className="flex items-center space-x-2 text-[10.5px] font-sans tracking-wide-caps text-verdell-ink-secondary font-medium">
        <span className="w-2 h-2 rounded-full bg-verdell-ochre animate-pulse" />
        <span className="text-verdell-ink-secondary group-hover:text-verdell-ink transition-colors">
          {progress.status} • {progress.tool}
        </span>
      </div>

      {/* Right Progress Slider & Percentage */}
      <div className="flex items-center space-x-3 flex-1 max-w-md ml-6">
        {/* Track */}
        <div className="h-1.5 flex-1 bg-verdell-parchment-border/80 rounded-full overflow-hidden relative">
          <div
            className="h-full bg-verdell-olive-light rounded-full transition-all duration-300 group-hover:bg-verdell-olive"
            style={{ width: `${progress.percent}%` }}
          />
        </div>

        {/* Numeric Percentage */}
        <span className="text-[11px] font-sans font-medium text-verdell-ink-secondary tracking-tight w-7 text-right">
          {progress.percent}%
        </span>
      </div>
    </div>
  );
};
