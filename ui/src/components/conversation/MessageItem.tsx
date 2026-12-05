import React from 'react';
import {
  Hand,
  Check,
  BookMarked,
  ChevronRight,
  Lock,
  Lightbulb,
} from 'lucide-react';
import { Message, Artifact, CanonProposal } from '../../data/mockData';
import { usePresentation } from '../../services/presentation';
import { ArtifactCard } from './ArtifactCard';
import { ProgressBar } from './ProgressBar';
import { LabText } from '../lab/LabText';

interface MessageItemProps {
  message: Message;
  onOpenViewer: (artifact: Artifact) => void;
  onOpenJob?: (jobId: string) => void;
  onOpenChapter?: (chapterId?: string) => void;
  onOpenAgents?: () => void;
  onOpenJobs?: () => void;
  onQuickAction?: (actionText: string) => void;
  onOpenActivity?: () => void;
  onAllowHandRaise?: (messageId: string, agentId: string) => void;
  onDismissHandRaise?: (messageId: string) => void;
  onAcceptCanonProposal?: (proposal: CanonProposal) => void;
  onDismissCanonProposal?: (proposalId: string) => void;
  onContinueDiscuss?: () => void;
}

export const MessageItem: React.FC<MessageItemProps> = ({
  message,
  onOpenViewer,
  onOpenJob,
  onOpenChapter,
  onOpenAgents,
  onOpenJobs,
  onQuickAction,
  onOpenActivity,
  onAllowHandRaise,
  onDismissHandRaise,
  onAcceptCanonProposal,
  onDismissCanonProposal,
}) => {
  const { t } = usePresentation();
  const isUser = message.role === 'user';
  const senderUpper = message.sender.toUpperCase();

  const getAvatar = () => {
    if (isUser) {
      return {
        initials: 'CH',
        bg: 'bg-verdell-coral text-verdell-chocolate border-1.5 border-verdell-chocolate',
      };
    }
    if (senderUpper === 'VERDELL') {
      return {
        initials: 'V',
        bg: 'bg-verdell-mustard text-verdell-chocolate border-1.5 border-verdell-chocolate',
      };
    }
    if (senderUpper === 'TALOS') {
      return {
        initials: 'T',
        bg: 'bg-verdell-powder text-verdell-chocolate border-1.5 border-verdell-chocolate',
      };
    }
    if (senderUpper === 'MUSE') {
      return {
        initials: 'M',
        bg: 'bg-verdell-lavender text-verdell-chocolate border-1.5 border-verdell-chocolate',
      };
    }
    return {
      initials: senderUpper.slice(0, 1),
      bg: 'bg-verdell-cream text-verdell-chocolate border-1.5 border-verdell-chocolate',
    };
  };

  const avatar = getAvatar();

  return (
    <div className="flex items-start space-x-3 mb-5 select-text">
      {/* Monogram Avatar Circle */}
      <div className="flex-shrink-0 mt-0.5 select-none">
        <div
          data-person={isUser}
          className={`message-avatar w-7 h-7 rounded-full flex items-center justify-center font-display text-xs font-bold shadow-xs ${avatar.bg}`}
        >
          {avatar.initials}
        </div>
      </div>

      {/* Message Content Body */}
      <div className="flex-1 min-w-0">
        {/* Header: Sender & Timestamp */}
        <div className="flex items-baseline space-x-2 mb-1 select-none">
          <span className="font-sans text-xs font-bold text-verdell-chocolate">
            {message.sender}
          </span>
          <span className="font-sans text-[9.5px] text-verdell-chocolate/70 font-semibold">
            {message.timestamp}
          </span>
        </div>

        {/* Editorial Text Content */}
        {message.content && (
          <div className={`font-sans text-[13px] leading-relaxed text-verdell-chocolate font-normal${isUser ? ' whitespace-pre-line' : ' message-text'}`}>
            {/* What Chris typed stays exactly as typed; replies render their lists and **emphasis**, never markup. */}
            {isUser ? message.content : <LabText text={message.content} />}
          </div>
        )}

        {/* 1. INSET JOB CARD (Warm biscuit cream background, dark chocolate border) */}
        {message.jobCard && (
          <div className="mt-3 p-4 rounded-xl border-1.5 border-verdell-chocolate bg-verdell-cream-surface shadow-instrument max-w-2xl animate-fadeIn">
            {/* Header: JOB on left, Status on right */}
            <div className="flex items-center justify-between text-[9.5px] font-bold tracking-wide-caps pb-1">
              <span className="text-verdell-chocolate uppercase">JOB</span>
              <span className="text-verdell-powder-dark uppercase font-bold tracking-wider">
                {message.jobCard.status}
              </span>
            </div>

            {/* Job Title */}
            <h4 className="font-sans font-bold text-sm text-verdell-chocolate">
              {message.jobCard.title}
            </h4>

            {/* Subtitle / summary */}
            <p className="font-sans text-[11px] text-verdell-chocolate/75 mt-0.5">
              {message.jobCard.tasksSummary}
            </p>

            {/* Assigned Agents + Action Button */}
            <div className="mt-3 pt-2.5 border-t border-verdell-chocolate/15 flex items-center justify-between flex-wrap gap-2">
              <div className="flex items-center space-x-2">
                {message.jobCard.assignedAgents.map((agent) => (
                  <div
                    key={agent.id}
                    className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-lg border border-verdell-chocolate/40 text-xs font-sans font-medium ${
                      agent.color === 'seafoam'
                        ? 'bg-verdell-seafoam/20 text-verdell-chocolate'
                        : agent.color === 'lavender'
                        ? 'bg-verdell-lavender/30 text-verdell-chocolate'
                        : 'bg-verdell-cream text-verdell-chocolate'
                    }`}
                  >
                    {agent.locked ? (
                      <Lock size={11} className="text-verdell-chocolate" />
                    ) : (
                      <Lightbulb size={11} className="text-verdell-chocolate" />
                    )}
                    <span className="font-bold text-xs">{agent.name}</span>
                    <span className="text-[10px] text-verdell-chocolate/75">
                      {agent.role}
                    </span>
                    {agent.active && (
                      <span className="w-1.5 h-1.5 rounded-full bg-verdell-seafoam ml-0.5" />
                    )}
                  </div>
                ))}
              </div>

              <button
                onClick={() => onOpenJob && onOpenJob(message.jobCard!.jobId)}
                className="flex items-center space-x-1 px-3 py-1.5 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-cream hover:bg-verdell-cream-light text-verdell-chocolate font-sans text-xs font-bold tracking-wide shadow-instrument transition-transform active:scale-95"
              >
                <span>OPEN JOB</span>
                <ChevronRight size={13} />
              </button>
            </div>
          </div>
        )}

        {/* 2. INSET JOB COMPLETED BANNER (Soft seafoam background #D2E7DF, matches visual north star) */}
        {message.jobCompletedBanner && (
          <div className="mt-3.5 space-y-3 max-w-2xl animate-fadeIn">
            {/* Divider */}
            <div className="flex items-center justify-center my-3">
              <div className="w-full border-t border-verdell-chocolate/20" />
              <span className="px-3 font-sans text-[9px] font-bold tracking-wide-caps text-verdell-chocolate/70 uppercase whitespace-nowrap">
                NEW ACTIVITY
              </span>
              <div className="w-full border-t border-verdell-chocolate/20" />
            </div>

            {/* Banner Box */}
            <div className="p-3.5 rounded-xl border-1.5 border-verdell-chocolate bg-verdell-seafoam-bg shadow-instrument flex items-center justify-between">
              <div className="flex items-center space-x-3 truncate pr-2">
                <div className="w-7 h-7 rounded-full border border-verdell-chocolate bg-verdell-seafoam text-verdell-chocolate flex items-center justify-center flex-shrink-0 shadow-2xs">
                  <Check size={14} strokeWidth={3} />
                </div>
                <div className="truncate">
                  <div className="flex items-center space-x-2">
                    <span className="text-[9px] font-bold tracking-wide-caps text-verdell-chocolate uppercase">
                      JOB COMPLETED
                    </span>
                    <span className="text-[8.5px] font-bold px-1.5 py-0.2 rounded bg-verdell-cream border border-verdell-chocolate text-verdell-chocolate">
                      DONE
                    </span>
                  </div>
                  <h4 className="font-sans font-bold text-xs text-verdell-chocolate truncate mt-0.5">
                    {message.jobCompletedBanner.title}
                  </h4>
                  <p className="font-sans text-[10.5px] text-verdell-chocolate/85 truncate">
                    {message.jobCompletedBanner.summary}
                  </p>
                </div>
              </div>

              <button
                onClick={() => onOpenJob && onOpenJob(message.jobCompletedBanner!.jobId)}
                className="flex-shrink-0 flex items-center space-x-1 px-3 py-1.5 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-cream hover:bg-verdell-cream-light text-verdell-chocolate font-sans text-xs font-bold shadow-instrument transition-transform active:scale-95"
              >
                <span>VIEW RESULTS</span>
                <ChevronRight size={13} />
              </button>
            </div>
          </div>
        )}

        {/* 3. QUICK ACTION SUGGESTION PILLS with colored dots */}
        {message.quickActions && message.quickActions.length > 0 && (
          <div className="mt-3 flex items-center flex-wrap gap-2 select-none">
            {message.quickActions.map((action, aIdx) => {
              const dotColor = 
                action.includes('SUGGEST') ? 'bg-verdell-seafoam' :
                action.includes('JOBS') ? 'bg-verdell-mustard' :
                action.includes('AGENTS') ? 'bg-verdell-coral' : 'bg-verdell-powder';

              return (
                <button
                  key={aIdx}
                  onClick={() => {
                    if (action.includes('SUGGEST')) onQuickAction && onQuickAction(action);
                    else if (action.includes('JOBS')) onOpenJobs && onOpenJobs();
                    else if (action.includes('AGENTS')) onOpenAgents && onOpenAgents();
                    else if (action.includes('CHAPTER')) onOpenChapter && onOpenChapter();
                  }}
                  className="flex items-center space-x-1.5 px-3 py-1 rounded-full border border-verdell-chocolate/40 bg-verdell-cream hover:bg-verdell-cream-light text-verdell-chocolate text-[10.5px] font-sans font-bold tracking-wide transition-all shadow-2xs active:scale-95"
                >
                  <span className={`w-1.5 h-1.5 rounded-full ${dotColor}`} />
                  <span>{action}</span>
                </button>
              );
            })}
          </div>
        )}

        {/* 4. Council Hand-Raising Card */}
        {message.handRaised && !message.handRaised.resolved && (
          <div className="mt-3.5 p-3.5 rounded-xl border-1.5 border-verdell-chocolate bg-verdell-cream shadow-instrument max-w-xl animate-fadeIn">
            <div className="flex items-start space-x-3">
              <div className="w-6 h-6 rounded-full border border-verdell-chocolate bg-verdell-mustard flex items-center justify-center text-verdell-chocolate flex-shrink-0 mt-0.5">
                <Hand size={13} />
              </div>
              <div>
                <div className="text-xs font-sans font-bold text-verdell-chocolate">
                  {message.handRaised.agentName} requested to speak:
                </div>
                <div className="text-xs font-serif italic text-verdell-chocolate/80 mt-0.5">
                  "{message.handRaised.reason}"
                </div>
              </div>
            </div>

            <div className="mt-3 flex items-center space-x-2 pt-2 border-t border-verdell-chocolate/15">
              <button
                onClick={() =>
                  onAllowHandRaise &&
                  onAllowHandRaise(message.id, message.handRaised!.agentId)
                }
                className="px-3 py-1.5 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-coral text-verdell-chocolate font-sans text-xs font-bold tracking-wide shadow-instrument transition-transform active:scale-95 flex items-center space-x-1.5"
              >
                <Check size={12} strokeWidth={3} />
                <span>Allow {message.handRaised.agentName} to Speak</span>
              </button>
              <button
                onClick={() =>
                  onDismissHandRaise && onDismissHandRaise(message.id)
                }
                className="px-3 py-1.5 rounded-lg border border-verdell-chocolate/30 bg-verdell-cream hover:bg-verdell-cream-warm text-verdell-chocolate text-xs font-sans font-bold transition-colors"
              >
                Dismiss
              </button>
            </div>
          </div>
        )}

        {/* 5. Inline Canon Proposal Card */}
        {message.canonProposal && message.canonProposal.status === 'PENDING' && (
          <div className="mt-3.5 p-4 rounded-xl border-1.5 border-verdell-chocolate bg-verdell-cream shadow-instrument max-w-xl animate-fadeIn">
            <div className="flex items-center justify-between mb-2">
              <div className="flex items-center space-x-1.5 text-[10.5px] font-sans font-bold tracking-wide-caps text-verdell-coral">
                <BookMarked size={14} />
                <span>{`${t('canon').toUpperCase()} PROPOSAL`}</span>
              </div>
              <span className="text-[10px] font-sans text-verdell-chocolate/60">
                by {message.canonProposal.proposedBy}
              </span>
            </div>

            <div className="font-sans font-bold text-xs text-verdell-chocolate mb-1.5">
              {message.canonProposal.title}
            </div>

            <div className="text-xs font-serif text-verdell-chocolate bg-black/[0.03] p-2.5 rounded-lg border border-verdell-chocolate/10 my-2">
              {message.canonProposal.proposedValue}
            </div>

            <div className="flex items-center space-x-2 mt-3 pt-2 border-t border-verdell-chocolate/15">
              <button
                onClick={() =>
                  onAcceptCanonProposal &&
                  onAcceptCanonProposal(message.canonProposal!)
                }
                className="px-3 py-1.5 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-coral text-verdell-chocolate text-xs font-sans font-bold shadow-instrument transition-transform active:scale-95 flex items-center space-x-1.5"
              >
                <Check size={12} strokeWidth={3} />
                <span>{t('canon.accept')}</span>
              </button>
              <button
                onClick={() =>
                  onDismissCanonProposal &&
                  onDismissCanonProposal(message.canonProposal!.id)
                }
                className="px-3 py-1.5 rounded-lg border border-verdell-chocolate/30 bg-verdell-cream hover:bg-verdell-cream-warm text-verdell-chocolate text-xs font-sans font-bold"
              >
                Dismiss
              </button>
            </div>
          </div>
        )}

        {/* 6. Creative Artifact Card (if present) */}
        {message.artifact && (
          <ArtifactCard
            artifact={message.artifact}
            onOpenViewer={onOpenViewer}
          />
        )}

        {/* 7. Progress Bar */}
        {message.progress && (
          <ProgressBar
            progress={message.progress}
            onOpenActivity={onOpenActivity}
          />
        )}
      </div>
    </div>
  );
};
