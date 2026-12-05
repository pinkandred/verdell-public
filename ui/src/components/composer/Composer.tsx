import React, { useState, useRef, useEffect } from 'react';
import {
  Paperclip,
  Plus,
  AtSign,
  BookMarked,
  Mic,
  ChevronDown,
  ArrowRight,
} from 'lucide-react';
import { AgentData } from '../../data/mockData';

interface ComposerProps {
  targetName?: string;
  simple?: boolean;
  disabled?: boolean;
  /** Changing this to a non-empty value puts the cursor in the message box.
   *  Used when a new idea begins, so the next step is where the caret already
   *  is rather than somewhere the user has to go looking for. */
  focusSignal?: string;
  hasActiveJob?: boolean;
  activeJobTitle?: string;
  isCouncil?: boolean;
  councilMembers?: AgentData[];
  onSendMessage: (text: string) => void;
  onPushToActiveJob?: (text: string) => void;
  onOpenFileModal?: () => void;
  onOpenVoiceModal?: () => void;
  onOpenCanonModal?: () => void;
}

export const Composer: React.FC<ComposerProps> = ({
  targetName = 'Verdell',
  simple = false,
  disabled = false,
  focusSignal = '',
  onSendMessage,
  onOpenFileModal,
  onOpenVoiceModal,
  onOpenCanonModal,
}) => {
  const [text, setText] = useState('');
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 120)}px`;
    }
  }, [text]);

  useEffect(() => {
    if (focusSignal) textareaRef.current?.focus();
  }, [focusSignal]);

  const handleSend = () => {
    if (!text.trim() || disabled) return;
    onSendMessage(text.trim());
    setText('');
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  if (simple) return <div className="studio-composer">
    <div className="studio-composer-inner">
      {onOpenFileModal && <button className="composer-attach" aria-label="Attach File" title="Attach File" disabled={disabled} onClick={onOpenFileModal}><Paperclip size={19} /></button>}
      <textarea aria-label={`Message ${targetName}`} disabled={disabled} ref={textareaRef} rows={1}
        value={text} onChange={e => setText(e.target.value)} onKeyDown={handleKeyDown}
        placeholder={`Message ${targetName}…`} />
      <button className="composer-send" onClick={handleSend} disabled={disabled || !text.trim()}><span>SEND</span><ArrowRight size={17} /></button>
    </div>
  </div>;

  return (
    <div className="p-3 border-t border-verdell-chocolate/10 bg-transparent flex-shrink-0 select-none">
      {/* Tactile Outlined Instrument Panel Box */}
      <div className="rounded-2xl border-1.5 border-verdell-chocolate bg-verdell-cream shadow-instrument p-3 space-y-2.5">
        {/* Top Input Row: Grip Dots + Paperclip + Auto-expanding Textarea */}
        <div className="flex items-start space-x-2.5">
          <div className="flex items-center space-x-1.5 text-verdell-chocolate/60 pt-1 flex-shrink-0">
            <span className="text-xs font-mono font-bold tracking-tighter">⋮⋮</span>
            <button
              onClick={onOpenFileModal}
              title="Attach File"
              className="p-0.5 hover:text-verdell-chocolate transition-colors"
            >
              <Paperclip size={14} className="text-verdell-chocolate" />
            </button>
          </div>

          <textarea
            aria-label={`Message ${targetName}`}
            disabled={disabled}
            ref={textareaRef}
            rows={1}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={`Message ${targetName}...`}
            className="flex-1 bg-transparent resize-none border-none outline-none font-sans text-xs text-verdell-chocolate placeholder-verdell-chocolate/60 leading-relaxed custom-scrollbar pt-0.5 min-h-[22px]"
          />
        </div>

        {/* Bottom Toolbar: Context Controls & Dusty Coral SEND Action */}
        <div className="flex items-center justify-between pt-1 border-t border-verdell-chocolate/10 flex-wrap gap-2">
          {/* Left Action Buttons */}
          <div className="flex items-center space-x-2">
            {/* + FILE */}
            <button
              onClick={onOpenFileModal}
              className="flex items-center space-x-1 px-2.5 py-1 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-cream hover:bg-verdell-cream-light text-verdell-chocolate font-sans text-[11px] font-bold tracking-wide shadow-instrument transition-transform active:scale-95"
            >
              <Plus size={11} strokeWidth={2.5} />
              <span>FILE</span>
            </button>

            {!simple && <>
            {/* @ AGENT */}
            <button
              onClick={() => setText((prev) => `${prev} @`)}
              className="flex items-center space-x-1 px-2.5 py-1 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-cream hover:bg-verdell-cream-light text-verdell-chocolate font-sans text-[11px] font-bold tracking-wide shadow-instrument transition-transform active:scale-95"
            >
              <AtSign size={11} strokeWidth={2.5} />
              <span>AGENT</span>
            </button>

            {/* A CANON */}
            <button
              onClick={onOpenCanonModal}
              className="flex items-center space-x-1 px-2.5 py-1 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-cream hover:bg-verdell-cream-light text-verdell-chocolate font-sans text-[11px] font-bold tracking-wide shadow-instrument transition-transform active:scale-95"
            >
              <BookMarked size={11} strokeWidth={2} />
              <span>CANON</span>
            </button>

            {/* VOICE v */}
            <button
              onClick={onOpenVoiceModal}
              className="flex items-center space-x-1 px-2.5 py-1 rounded-lg border-1.5 border-verdell-chocolate bg-verdell-cream hover:bg-verdell-cream-light text-verdell-chocolate font-sans text-[11px] font-bold tracking-wide shadow-instrument transition-transform active:scale-95"
            >
              <Mic size={11} strokeWidth={2} />
              <span>VOICE</span>
              <ChevronDown size={11} />
            </button>
            </>}
          </div>

          {/* Right: Dusty Coral SEND Button */}
          <button
            onClick={handleSend}
            disabled={disabled || !text.trim()}
            className="flex items-center space-x-1.5 px-4 py-1.5 rounded-xl border-1.5 border-verdell-chocolate bg-verdell-coral hover:bg-verdell-coral-hover text-verdell-chocolate font-sans text-xs font-bold tracking-wide shadow-instrument disabled:opacity-60 transition-transform active:scale-95"
          >
            <div className="w-4 h-4 rounded-full border border-verdell-chocolate flex items-center justify-center text-[9px] font-bold">
              @
            </div>
            <span>SEND</span>
            <ArrowRight size={12} strokeWidth={2.5} />
          </button>
        </div>
      </div>
    </div>
  );
};
