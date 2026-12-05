export type AutonomyProfile = 'guided' | 'balanced' | 'high' | 'custom';

export interface PrimeArtifact {
  id: string;
  name: string;
  category: 'Images' | 'Video' | 'Audio' | 'Documents' | 'Code';
  type: 'image' | 'video' | 'audio' | 'doc' | 'code';
  size: string;
  previewUrl?: string;
  description: string;
  immutable: true;
  originJob?: string;
  artifactId?: string;
  promotedDate: string;
  lampColor: 'blue' | 'seafoam' | 'coral' | 'lavender';
  linkedCanonId?: string;
}

export interface Artifact {
  id: string;
  name: string;
  size: string;
  duration?: string;
  previewUrl: string;
  type: 'video' | 'image' | 'audio' | 'code' | 'doc';
  description?: string;
  producingAgent?: string;
  producedDate?: string;
  originJob?: string;
  linkedCanon?: string;
}

export interface ProgressState {
  tool: string;
  percent?: number;
  status: 'WORKING' | 'IDLE' | 'COMPLETED' | 'RETRYING' | 'WAITING_INPUT';
  message?: string;
}

export interface CanonProposal {
  id: string;
  title: string;
  category: 'World' | 'Characters' | 'Kinematics' | 'Visual' | 'Constraints';
  currentValue?: string;
  proposedValue: string;
  status: 'PENDING' | 'ACCEPTED' | 'DISMISSED';
  isConflict?: boolean;
  proposedBy: string;
}

export interface DiscussTurn {
  agentId: string;
  agentName: string;
  content: string;
  status: 'spoken' | 'passed' | 'speaking';
}

export interface JobCardPayload {
  jobId: string;
  title: string;
  // The five public Job states the daemon actually reports, plus the two the
  // prototype used. A real Job can be queued or waiting on the user, and
  // neither of those is "in progress" or "blocked".
  status: 'QUEUED' | 'IN PROGRESS' | 'NEEDS YOU' | 'BLOCKED' | 'COMPLETED' | 'FAILED';
  tasksSummary: string;
  assignedAgents: {
    id: string;
    name: string;
    role: string;
    locked?: boolean;
    active?: boolean;
    color: 'coral' | 'lavender' | 'mustard' | 'powder' | 'seafoam';
  }[];
}

export interface JobCompletedPayload {
  jobId: string;
  title: string;
  summary: string;
}

export interface Message {
  id: string;
  sender: string;
  role: 'user' | 'assistant' | 'system';
  timestamp: string;
  content: string;
  artifact?: Artifact;
  progress?: ProgressState;
  jobCard?: JobCardPayload;
  jobCompletedBanner?: JobCompletedPayload;
  quickActions?: string[];
  handRaised?: {
    agentId: string;
    agentName: string;
    reason: string;
    resolved?: boolean;
    allowed?: boolean;
  };
  canonProposal?: CanonProposal;
  discussRound?: {
    roundNumber: number;
    turns: DiscussTurn[];
    isComplete: boolean;
  };
}

export interface AgentModel {
  id: string;
  provider: string;
  name: string;
  type: 'cloud' | 'local';
  context: string;
}

export interface AgentData {
  id: string;
  name: string;
  role: string;
  status: 'AVAILABLE' | 'BUSY' | 'OFFLINE';
  avatarInitials: string;
  accentColor?: string;
  overview: string;
  currentModel: AgentModel;
  assignedProjects: string[];
  durableExperience: string[];
  philosophy: {
    title: string;
    body: string;
    principles: { title: string; desc: string }[];
    references: string[];
  };
  directives: {
    operational: string[];
    constraints: string[];
  };
  skills: string[];
  tools: { id: string; name: string; description: string; status: 'active' | 'standby' }[];
  psyche: {
    archetype: string;
    temperance: number;
    precision: number;
    creativity: number;
  };
}

export interface AutonomySettings {
  masterAutonomy: boolean;
  globalProfile: AutonomyProfile;
  autoCreateSpecialists: boolean;
  autoSwitchModels: boolean;
  autoChooseCompetingSolutions: boolean;
  autoReplanJobs: boolean;
  autoInstallMCPs: boolean;
  autoModifyDirectives: boolean;
  showExecutionPlanBeforeStart: boolean;
  spendingLimits: {
    perJob: number;
    daily: number;
    monthly: number;
    currency: string;
  };
}

// -------------------------------------------------------------
// Default Autonomy Settings
// -------------------------------------------------------------
export const DEFAULT_AUTONOMY_SETTINGS: AutonomySettings = {
  masterAutonomy: true,
  globalProfile: 'balanced',
  autoCreateSpecialists: false,
  autoSwitchModels: true,
  autoChooseCompetingSolutions: true,
  autoReplanJobs: true,
  autoInstallMCPs: false,
  autoModifyDirectives: false,
  showExecutionPlanBeforeStart: false,
  spendingLimits: {
    perJob: 2.50,
    daily: 10.00,
    monthly: 50.00,
    currency: '$',
  },
};

// -------------------------------------------------------------
// Autonomy Profile Explanations
// -------------------------------------------------------------
export const AUTONOMY_PROFILE_DESCRIPTIONS: Record<AutonomyProfile, { name: string; tag: string; description: string }> = {
  guided: {
    name: 'Guided',
    tag: 'TIGHT USER CONTROL',
    description: 'Verdell proposes decomposed plans, agent assignments, and candidate solutions for explicit confirmation before executing.',
  },
  balanced: {
    name: 'Balanced',
    tag: 'RECOMMENDED DEFAULT',
    description: 'Verdell autonomously coordinates specialists, runs parallel branches, and performs quality retries quietly. Major approvals and truth modifications prompt the user.',
  },
  high: {
    name: 'High Autonomy',
    tag: 'END-TO-END EXECUTION',
    description: 'Verdell coordinates roadmap phases, decomposes jobs, routes tasks to specialists, iterates candidate solutions against truth, and closes verified criteria without routine prompts.',
  },
  custom: {
    name: 'Custom',
    tag: 'GRANULAR SUB-TOGGLES',
    description: 'Fine-tune specific permissions for agent creation, model routing, directive modifications, and tool bindings.',
  },
};

