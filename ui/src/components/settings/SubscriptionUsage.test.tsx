import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SubscriptionUsage, UsageView } from './SubscriptionUsage';

const view: UsageView = {
  job_share_percent: 10,
  subscriptions: [
    { subscription: 'claude-cli', name: 'Claude', left_percent: 94, resets_at: 1796850000, verdell_percent: 4,
      verdell_share_percent: 50, members: [] },
    { subscription: 'agy-cli', name: 'Gemini (Antigravity)', left_percent: null, resets_at: null, verdell_percent: 0,
      verdell_share_percent: 50, members: [] },
  ],
};

describe('SubscriptionUsage', () => {
  it('shows what is left of each subscription and says so when it has not been read', async () => {
    render(<SubscriptionUsage load={() => Promise.resolve(view)} />);
    expect(await screen.findByText('94% left')).toBeTruthy();
    expect(screen.getByText('Not read yet')).toBeTruthy();
    expect(screen.getByText('Verdell used 4% of its 50%')).toBeTruthy();
  });
});
