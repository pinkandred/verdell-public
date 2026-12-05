import React, { useRef, useEffect } from 'react';
import { Message, Artifact, CanonProposal } from '../../data/mockData';
import { MessageItem } from './MessageItem';

interface ConversationViewProps {
  messages: Message[];
  showHeader?: boolean;
  scrollToLatest?: boolean;
  children?: React.ReactNode;
  activeConversationTitle?: string;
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

export const ConversationView: React.FC<ConversationViewProps> = ({
  messages,
  children,
  showHeader = true,
  scrollToLatest = true,
  activeConversationTitle = 'VERDELL',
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
  onContinueDiscuss,
}) => {
  const bottomRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (scrollToLatest) bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    else contentRef.current?.querySelector('.product-proposal')?.scrollIntoView({ block: 'start' });
  }, [messages, scrollToLatest]);

  return (
    <div className="conversation-surface flex-1 flex flex-col h-full bg-graph-grid overflow-hidden relative select-none">
      {/* Top Attached Tab Header matching reference */}
      {showHeader && <div className="px-6 pt-2.5 pb-2 flex items-center justify-between border-b border-verdell-chocolate/10 flex-shrink-0">
        {/* Attached Tab Pill */}
        <div className="flex items-center">
          <div className="px-3.5 py-1 rounded-t-lg border-t-1.5 border-x-1.5 border-b-0 border-verdell-chocolate bg-verdell-cream shadow-xs text-[10.5px] font-sans font-bold tracking-wide-caps text-verdell-chocolate uppercase">
            {activeConversationTitle}
          </div>
        </div>

        {/* Timestamp */}
        <div className="font-sans text-[10.5px] font-bold text-verdell-chocolate/60 tracking-wider uppercase">
          {new Date().toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}
        </div>
      </div>}

      {/* Messages Stream */}
      <div className="conversation-stream flex-1 overflow-y-auto px-6 py-4 custom-scrollbar select-text">
        <div ref={contentRef} className="conversation-content max-w-3xl mx-auto">
          {messages.map((msg) => (
            <MessageItem
              key={msg.id}
              message={msg}
              onOpenViewer={onOpenViewer}
              onOpenJob={onOpenJob}
              onOpenChapter={onOpenChapter}
              onOpenAgents={onOpenAgents}
              onOpenJobs={onOpenJobs}
              onQuickAction={onQuickAction}
              onOpenActivity={onOpenActivity}
              onAllowHandRaise={onAllowHandRaise}
              onDismissHandRaise={onDismissHandRaise}
              onAcceptCanonProposal={onAcceptCanonProposal}
              onDismissCanonProposal={onDismissCanonProposal}
              onContinueDiscuss={onContinueDiscuss}
            />
          ))}
          {children}
          <div ref={bottomRef} />
        </div>
      </div>
    </div>
  );
};
