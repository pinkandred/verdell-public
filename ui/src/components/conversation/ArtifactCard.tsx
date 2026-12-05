import React from 'react';
import { Check } from 'lucide-react';
import { Artifact } from '../../data/mockData';

interface ArtifactCardProps {
  artifact: Artifact;
  onOpenViewer: (artifact: Artifact) => void;
  onUseInProject?: (artifact: Artifact) => void;
}

export const ArtifactCard: React.FC<ArtifactCardProps> = ({
  artifact,
  onOpenViewer,
  onUseInProject,
}) => {
  const [usedInProject, setUsedInProject] = React.useState(false);

  const handleUse = (e: React.MouseEvent) => {
    e.stopPropagation();
    setUsedInProject(true);
    if (onUseInProject) onUseInProject(artifact);
    setTimeout(() => setUsedInProject(false), 2500);
  };

  return (
    <div className="w-full max-w-2xl mt-4 mb-3 select-none">
      {/* Media Container */}
      <div
        onClick={() => onOpenViewer(artifact)}
        className="group relative rounded-t-lg overflow-hidden bg-black/10 border border-black/[0.08] cursor-pointer shadow-sm transition-all duration-200 hover:border-verdell-terracotta/40"
      >
        {/* 16:9 Image Preview */}
        <div className="w-full aspect-[16/6.8] sm:aspect-[16/7] relative overflow-hidden bg-[#c4987f]">
          <img
            src={artifact.previewUrl}
            alt={artifact.name}
            className="w-full h-full object-cover object-center transition-transform duration-300 group-hover:scale-[1.01]"
          />
          {/* Subtle vignette / overlay */}
          <div className="absolute inset-0 bg-gradient-to-t from-black/20 via-transparent to-transparent" />

          {/* Center Play Button Overlay */}
          <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
            <div className="w-13 h-13 rounded-full bg-[#f3ece0]/90 backdrop-blur-sm border border-white/40 flex items-center justify-center shadow-md transition-transform duration-200 group-hover:scale-108">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="#3a422d" className="ml-1">
                <polygon points="5 3 19 12 5 21 5 3" />
              </svg>
            </div>
          </div>
        </div>

        {/* Bottom File Metadata Bar */}
        <div className="bg-[#e4dac4] px-4 py-2.5 flex items-center justify-between text-xs font-sans text-verdell-ink border-t border-black/[0.06]">
          <div className="flex items-center space-x-2">
            <span className="text-verdell-ink-secondary">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <rect width="18" height="18" x="3" y="3" rx="2" />
                <path d="M7 3v18" />
                <path d="M3 7.5h18" />
                <path d="M3 16.5h18" />
              </svg>
            </span>
            <span className="font-mono text-[11px] text-verdell-ink tracking-tight font-medium">
              {artifact.name}
            </span>
          </div>

          <div className="flex items-center space-x-4 text-[11px] font-sans text-verdell-ink-secondary">
            <span>{artifact.size}</span>
            {artifact.duration && <span>{artifact.duration}</span>}
          </div>
        </div>
      </div>

      {/* Artifact Action Bar */}
      <div className="mt-2.5 flex items-center space-x-3 text-[10px] font-sans tracking-wide-caps text-verdell-terracotta font-medium">
        <button
          onClick={handleUse}
          className="hover:text-verdell-terracotta-dark transition-colors flex items-center space-x-1"
        >
          {usedInProject ? (
            <>
              <Check size={11} className="text-[#5b8a54]" />
              <span className="text-[#5b8a54]">ADDED TO PROJECT</span>
            </>
          ) : (
            <span>USE IN PROJECT</span>
          )}
        </button>

        <span className="text-black/20 font-light">|</span>

        <button
          onClick={() => onOpenViewer(artifact)}
          className="hover:text-verdell-terracotta-dark transition-colors"
        >
          OPEN
        </button>

        <span className="text-black/20 font-light">|</span>

        <button
          onClick={() => onOpenViewer(artifact)}
          className="hover:text-verdell-terracotta-dark transition-colors"
          title="Details"
        >
          ···
        </button>
      </div>
    </div>
  );
};
