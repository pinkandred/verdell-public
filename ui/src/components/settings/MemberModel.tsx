/**
 * A Collective member's model, where the member is.
 *
 * The product rule this holds, and the only reason it is a separate component
 * rather than a `RouteChooser` dropped into a card: **identity is not routing.**
 * The single write path here sends a provider account and a model and nothing
 * else. There is no field, no handler and no code path by which changing which
 * model somebody speaks through could change their name, role, personality,
 * memory, project membership or capability grants.
 *
 * Inheritance is expressed as two empty strings, which is how the daemon spells
 * "this member has no route of its own" — the resolver then falls to the
 * project, then the installation, then a refusal.
 *
 * There is no member-level fallback, and that is stated rather than mocked up: a
 * fallback lives on a route row, and an agent record has no column to hold one.
 */
import React from 'react';
import type { EffectiveRoute, ProviderDescription, ProviderModel } from '../../lib/api';
import type { ModelsStatus } from '../../lib/models';
import { RouteChooser } from './RouteChooser';

export interface MemberModelProps {
  member: { id: string; name: string };
  providers: ProviderDescription[];
  /** The member's own route, or null when it inherits. */
  configured: { account: string; model: string } | null;
  effective: EffectiveRoute | null;
  projectName?: string;
  busy?: boolean;
  /** An empty account means inherit; the caller clears the member's route. */
  onChoose: (account: string, model: string) => Promise<void> | void;
  modelsFor: (accountId: string) => Array<ProviderModel | string>;
  modelCatalogFor?: (accountId: string) => ProviderModel[];
  modelStatusFor?: (accountId: string) => ModelsStatus;
  onNeedModels?: (accountId: string) => void;
}

export const MemberModel: React.FC<MemberModelProps> = ({
  member,
  providers,
  configured,
  effective,
  projectName,
  busy = false,
  onChoose,
  modelsFor,
  modelCatalogFor,
  modelStatusFor,
  onNeedModels,
}) => (
  <RouteChooser
    label={`${member.name}'s model`}
    description={`Which model ${member.name} speaks through. Changing it does not change who they are, what they remember, or what they are allowed to do.`}
    providers={providers}
    configured={configured}
    effective={effective}
    agentName={member.name}
    projectName={projectName}
    inheritLabel={projectName ? `Inherit ${projectName}'s model` : 'Inherit the project default'}
    allowFallback={false}
    fallbackNote="A fallback is set for the project or the installation, not for one member."
    busy={busy}
    modelsFor={modelsFor}
    modelCatalogFor={modelCatalogFor}
    modelStatusFor={modelStatusFor}
    onNeedModels={onNeedModels}
    onChoose={(choice) => void onChoose(choice.account, choice.model)}
    onInherit={() => void onChoose('', '')}
  />
);
