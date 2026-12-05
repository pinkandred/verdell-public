/**
 * Verdell UI Lexicon Module
 * §21.2 & §21.3 Lexicon & Visibility Architecture:
 * One backend, one lexicon, one visibility map.
 * Translates canonical keys to user-facing labels based on Experience mode:
 * - verdell: Expressive, tactile workstation metaphor (Collaborator, Council, Canon, Prime Artifact, etc.)
 * - standard: Conventional professional AI-agent product (Specialist, Team Review, Established Facts, Key Artifact, etc.)
 */

export type ExperienceMode = 'verdell' | 'standard';

export interface LexiconEntry {
  verdell: string;
  standard: string;
}

/**
 * Authoritative canonical lexicon mapping (§21.3)
 */
export const LEXICON: Record<string, LexiconEntry> = {
  // Navigation & Major Sections
  work: { verdell: 'Work', standard: 'Tasks' },
  'agent': { verdell: 'Collaborator', standard: 'Specialist' },
  'agents': { verdell: 'Collaborators', standard: 'Specialists' },
  'roster': { verdell: 'Collaborators on this Project', standard: 'Project team' },
  'casting': { verdell: 'Casting', standard: 'Team setup' },
  'candidate': { verdell: 'Prospective collaborator', standard: 'Proposed specialist' },
  'candidates': { verdell: 'Prospective collaborators', standard: 'Proposed specialists' },
  'casting.reroll': { verdell: 'Re-roll', standard: 'Regenerate' },
  'casting.lock': { verdell: 'Lock', standard: 'Keep' },
  'casting.direction': { verdell: 'Direction', standard: 'Adjustment note' },
  'council.considering': { verdell: 'The Council is considering the question…', standard: 'The team is considering the question…' },
  'council.question_label': { verdell: 'Council question', standard: 'Review question' },
  'council.convene': { verdell: 'Convene Council', standard: 'Convene review' },
  'council': { verdell: 'Council', standard: 'Team Review' },
  'council.conversation': { verdell: 'Council conversation', standard: 'Team review conversation' },
  'council.messages': { verdell: 'Council messages', standard: 'Team review messages' },
  'council.message_label': { verdell: 'Message the Council', standard: 'Message the team' },
  'council.convening': { verdell: 'Convening the Council…', standard: 'Starting the review…' },
  'council.answering': { verdell: 'The Council is still answering.', standard: 'The team is still answering.' },
  'council.no_project': { verdell: 'Open a project to talk with its Council.', standard: 'Open a project to start a team review.' },
  'councils': { verdell: 'Councils', standard: 'Team Reviews' },
  'council.position': { verdell: 'Position', standard: 'Assessment' },
  'council.hand': { verdell: 'Raised hand', standard: 'Needs your input' },
  'council.hands': { verdell: 'Raised hands', standard: 'Needs your input' },
  'psyche': { verdell: 'Psyche', standard: 'Working Profile' },
  'stance': { verdell: 'Trait', standard: 'Learned preference' },
  'stances': { verdell: 'Traits', standard: 'Learned preferences' },
  'evidence': { verdell: 'Experience', standard: 'Activity record' },
  'past_lives': { verdell: 'Past Lives', standard: 'Archived Specialists' },
  'past_life': { verdell: 'Past Life', standard: 'Archived specialist' },
  'essence': { verdell: 'Essence', standard: 'Distilled summary' },
  'lesson': { verdell: 'Lesson', standard: 'Learned practice' },
  'life': { verdell: 'Life', standard: 'Service period' },
  'retire': { verdell: 'Retire', standard: 'Archive' },
  'restore': { verdell: 'Restore', standard: 'Reactivate' },
  'restore.continue': { verdell: 'Continue Life', standard: 'Resume with history' },
  'restore.fresh': { verdell: 'Fresh Chapter', standard: 'Resume with a clean slate' },
  'reincarnate': { verdell: 'Reincarnate', standard: 'Create from Previous Experience' },
  'reincarnation': { verdell: 'Reincarnation', standard: 'Creation from Previous Experience' },
  'lineage': { verdell: 'Lineage', standard: 'Inheritance History' },
  'chapter': { verdell: 'Chapter', standard: 'Phase' },
  'chapters': { verdell: 'Chapters', standard: 'Phases' },
  'concept': { verdell: 'Concept Phase', standard: 'Exploration' },
  'concepts': { verdell: 'Concepts', standard: 'Explorations' },
  'concept.artifact': { verdell: 'Concept Artifact', standard: 'Exploratory artifact' },
  'project': { verdell: 'Project', standard: 'Project' },
  'projects': { verdell: 'Projects', standard: 'Projects' },
  'canon': { verdell: 'Canon', standard: 'Established Facts' },
  'canons': { verdell: 'Canon Entries', standard: 'Established Facts' },
  'prime': { verdell: 'Prime Artifact', standard: 'Key Artifact' },
  'primes': { verdell: 'Prime Artifacts', standard: 'Key Artifacts' },
  'prime.plural': { verdell: 'Prime Artifacts', standard: 'Key Artifacts' },
  'library': { verdell: 'Library', standard: 'Project Files' },

  // Contextual UI phrases
  'casting.title': { verdell: 'Casting Studio', standard: 'Team Setup' },
  'casting.subtitle': { verdell: 'Meet your collaborators', standard: 'Proposed team' },
  'casting.reroll_team': { verdell: 'Re-roll Team', standard: 'Regenerate Team' },
  'casting.reroll_slot': { verdell: 'Re-roll', standard: 'Regenerate' },
  'casting.lock_title': { verdell: 'Lock candidate in place', standard: 'Keep specialist' },
  'casting.unlock_title': { verdell: 'Unlock candidate', standard: 'Allow adjustment' },
  'casting.add_slot': { verdell: 'Add Collaborator', standard: 'Add Specialist' },
  'casting.note': { verdell: 'Casting Note', standard: 'Specialist Note' },
  'casting.analyzing': {
    verdell: 'Verdell is analyzing outcome and composing the creative team...',
    standard: 'Analyzing outcome and assembling proposed team...',
  },

  'council.title': { verdell: 'Council', standard: 'Team Review' },
  'council.subtitle': { verdell: 'Autonomous Agent Deliberation', standard: 'Team Review & Alignment' },
  'council.desc': {
    verdell: "Independent positions from selected agents. Proposed actions still require Verdell's normal policy path.",
    standard: "Independent assessments from selected specialists. Proposed actions follow standard policy controls.",
  },
  'council.call': { verdell: 'CALL COUNCIL', standard: 'REQUEST TEAM REVIEW' },
  'council.in_session': { verdell: 'COUNCIL IN SESSION…', standard: 'REVIEW IN SESSION…' },
  'council.empty': {
    verdell: 'No Council sessions for this Project yet.',
    standard: 'No Team Review sessions for this Project yet.',
  },

  'canon.title': { verdell: 'Canon', standard: 'Established Facts' },
  'canon.subtitle': { verdell: 'Authoritative Project Lore', standard: 'Authoritative Project Knowledge' },
  'canon.desc': {
    verdell: 'Canon defines immutable physical, aesthetic, and architectural boundaries. Every specialist agent respects Canon across all parallel branches.',
    standard: 'Established Facts define verified specifications, constraints, and project rules that all specialists respect across operations.',
  },
  'canon.entry': { verdell: 'Canon Entry', standard: 'Fact Entry' },
  'canon.rule': { verdell: 'Canon Rule', standard: 'Established Fact' },
  'canon.rules': { verdell: 'Canon Rules', standard: 'Established Facts' },
  'canon.proposals': { verdell: 'Canon Proposals', standard: 'Proposed Facts' },
  'canon.accept': { verdell: 'Accept into Canon', standard: 'Accept into Established Facts' },
  'canon.replace': { verdell: 'Replace Canon', standard: 'Update Established Fact' },
  'canon.delete': { verdell: 'Delete Canon Entry (Protected)', standard: 'Delete Fact Entry (Protected)' },
  'canon.edit': { verdell: 'Edit Canon Rule', standard: 'Edit Established Fact' },
  'canon.invariants': { verdell: 'Canon Invariants', standard: 'Established Constraints' },
  'canon.nav_label': { verdell: 'CANON & SPECIFICATION', standard: 'ESTABLISHED FACTS & SPECS' },

  'library.title': { verdell: 'Library', standard: 'Project Files' },
  'library.nav_label': { verdell: 'LIBRARY & SOURCE FILES', standard: 'PROJECT FILES & ARTIFACTS' },
  'library.promote_prime': { verdell: 'Promote to Prime Artifact', standard: 'Promote to Key Artifact' },
  'library.empty_primes': {
    verdell: 'No Prime Artifacts have been promoted for this Project.',
    standard: 'No Key Artifacts have been promoted for this Project.',
  },

  'prime.title': { verdell: 'Prime Artifact', standard: 'Key Artifact' },
  'prime.delete': { verdell: 'Delete Prime Artifact (Protected)', standard: 'Delete Key Artifact (Protected)' },
  'prime.derive': { verdell: 'Derive Copy to Library', standard: 'Derive Copy to Project Files' },
  'prime.warning': {
    verdell: 'Prime Artifacts are never modified in place. Creating a copy places a new mutable draft into the working Library. If approved later, it can replace this Prime.',
    standard: 'Key Artifacts are never modified in place. Creating a copy places a new mutable draft into Project Files. If approved later, it can replace this Key Artifact.',
  },
  'prime.hard_delete_warning': {
    verdell: 'Prime Artifacts are the project’s definitive immutable shared truth. Deleting this artifact will sever shared references for all agents working in this project.',
    standard: 'Key Artifacts are the project’s definitive verified reference material. Deleting this artifact will remove references for all specialists.',
  },

  'chapter.title': { verdell: 'Chapter', standard: 'Phase' },
  'chapter.new': { verdell: 'Plan New Chapter', standard: 'Plan New Phase' },
  'chapter.roadmap': { verdell: 'Chapter Roadmap', standard: 'Phase Roadmap' },
  'chapter.details': { verdell: 'Chapter Details', standard: 'Phase Details' },
  'chapter.close': { verdell: 'Validate & Close Chapter', standard: 'Validate & Complete Phase' },
  'chapter.completed': { verdell: 'Chapter Latched & Completed', standard: 'Phase Latched & Completed' },
  'chapter.override': { verdell: 'Chapter Override:', standard: 'Phase Override:' },
  'chapter.work_title': { verdell: 'Project Work & Chapters', standard: 'Project Work & Phases' },
  'chapter.closed_count': { verdell: 'Chapters Closed', standard: 'Phases Completed' },

  'past_lives.nav_label': { verdell: 'PAST LIVES & ARCHIVE', standard: 'ARCHIVED SPECIALISTS & PAST RUNS' },
  'past_lives.title': { verdell: 'Past Lives', standard: 'Archived Specialists' },

  'psyche.tab': { verdell: 'PSYCHE & WORKING PROFILE', standard: 'WORKING PROFILE & PREFERENCES' },
  'psyche.taught': { verdell: 'what this project taught her', standard: 'learned preferences and evidence counts' },

  'nav.agents': { verdell: 'COLLABORATORS', standard: 'SPECIALISTS' },
  'nav.library': { verdell: 'LIBRARY', standard: 'FILES' },
  'nav.council': { verdell: 'COUNCIL', standard: 'TEAM REVIEW' },
  'nav.work': { verdell: 'WORK', standard: 'WORK' },

  // Candidate attributes & Casting
  'candidate.aesthetic': { verdell: 'Aesthetic', standard: 'Aesthetic' },
  'candidate.voice': { verdell: 'Voice', standard: 'Style' },
  'casting.org_for': { verdell: 'Verdell designs the creative organisation for', standard: 'Proposed team for' },
  'casting.accept_team': { verdell: 'Accept Team & Start Project', standard: 'Accept Team Configuration' },
  'casting.locked_status': { verdell: 'locked', standard: 'kept' },
  'casting.release': { verdell: 'Unlock candidate', standard: 'Release specialist' },

  // Agent Profile
  'profile.identity_status': { verdell: 'ACTIVE SPECIALIST IDENTITY', standard: 'WORKING PROFILE' },
  'profile.notebook_header': { verdell: 'EDITORIAL NOTEBOOK • MOOD BOARD & PRINCIPLES', standard: 'OPERATING PRINCIPLES • CORE GUIDELINES' },
  'profile.save_philosophy': { verdell: 'Save Philosophy', standard: 'Save Principles' },
  'profile.principles_header': { verdell: 'AESTHETIC & KINETIC PRINCIPLES', standard: 'CORE GUIDELINES & SPECIFICATIONS' },
  'profile.directives_header': { verdell: 'OPERATIONAL CONTROL & CONSTRAINTS', standard: 'TASK ASSIGNMENT & BOUNDARY RULES' },
  'profile.directives_title': { verdell: 'Agent Directives', standard: 'Assigned Tasks & Directives' },
  'profile.active_directives': { verdell: 'MANDATORY BEHAVIORAL DIRECTIVES', standard: 'ACTIVE OPERATIONAL DIRECTIVES' },
  'profile.dossier_header': { verdell: 'AGENT DOSSIER', standard: 'SYSTEM SPECIALIST SPECIFICATION' },
  'profile.capabilities_title': { verdell: 'Registered Skills', standard: 'Specialist Capabilities' },
  'profile.tools_header': { verdell: 'INTEGRATIONS & MCP TOOLS', standard: 'SYSTEM TOOLS & CAPABILITIES' },
  'profile.tools_title': { verdell: 'Connected Tooling', standard: 'Connected Tools' },
  'profile.memory_header': { verdell: 'PERSISTENT & ISOLATED SPECIALIST MEMORY', standard: 'ACTIVITY RECORD & CAPABILITY MEMORY' },
  'profile.memory_title': { verdell: 'Durable Working Experience', standard: 'Activity & Learning History' },

  // Agent Profile Tabs (§21.4)
  'profile.tab.philosophy': { verdell: 'PHILOSOPHY', standard: 'OPERATING PRINCIPLES' },
  'profile.tab.directives': { verdell: 'DIRECTIVES', standard: 'ASSIGNED TASKS' },
  'profile.tab.overview': { verdell: 'OVERVIEW', standard: 'WORKING PROFILE' },
  'profile.tab.skills': { verdell: 'SKILLS', standard: 'CAPABILITIES' },
  'profile.tab.tools': { verdell: 'TOOLS', standard: 'TOOLS & INTEGRATIONS' },
  'profile.tab.preferences': { verdell: 'PREFERENCES', standard: 'PREFERENCES' },
  'profile.tab.memory': { verdell: 'EXPERIENCE & MEMORY', standard: 'ACTIVITY & MEMORY' },
  'profile.tab.model': { verdell: 'MODEL', standard: 'MODEL CONFIG' },

  // View headers & labels
  'work.roadmap_header': { verdell: 'OUTCOME PROGRESSION', standard: 'PROGRESSION' },
  'canon.spec_header': { verdell: 'AUTHORITATIVE PROJECT TRUTH & INVARIANTS', standard: 'VERIFIED SPECIFICATIONS & CONSTRAINTS' },
  'canon.invariants_title': { verdell: 'What Verdell Knows to be True', standard: 'Project Invariants & Specifications' },
  'council.surface_label': { verdell: 'REAL COORDINATION', standard: 'TEAM REVIEW SURFACE' },
  'council.discuss_action': { verdell: 'Start a discussion', standard: 'Request Team Assessment' },
  'library.storage_label': { verdell: 'PROJECT REPOSITORY & MATERIAL ARTIFACTS', standard: 'PROJECT STORAGE & FILE ARTIFACTS' },
  'library.primes_description': { verdell: 'Immutable definitive project truth assets.', standard: 'Verified reference material assets.' },
};

/**
 * Translate a canonical key to the appropriate display label.
 */
export function translate(key: string, experience: ExperienceMode, fallback?: string): string {
  const entry = LEXICON[key.toLowerCase()];
  if (entry) {
    return experience === 'standard' ? entry.standard : entry.verdell;
  }
  return fallback !== undefined ? fallback : key;
}

/**
 * Shorthand helper matching t('canonical.key') syntax specified in §21.2
 */
export function t(key: string, experience: ExperienceMode = 'verdell', fallback?: string): string {
  return translate(key, experience, fallback);
}

export const UI_LEXICON = LEXICON;

/**
 * Canonical domain state constructors.
 * Domain state is persisted independently of presentation mode (§21.1 / §29.6).
 */
export function formatChapterDisplayTitle(title: string, experience: ExperienceMode): string {
  if (experience === 'standard') {
    // Canonical generated chapter titles (e.g. "Chapter 1") are translated to "Phase 1".
    // User-authored titles (e.g. "The Chapter House") are preserved without global rewriting (§21.1).
    return title.replace(/^Chapter\s+(\d+)$/i, 'Phase $1');
  }
  return title;
}
