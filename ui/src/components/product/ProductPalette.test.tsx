/** The palette a person can look at, and provenance that stays honest.
 *
 *  Both come from the first post-approval observation run. The approved
 *  `aesthetic.palette` was prose — no hex value existed anywhere until a worker
 *  wrote the art direction bible two minutes after approval — so the user
 *  approved a palette they could not see. And several Google Images results
 *  carry no readable source label, which the backend records honestly as
 *  `original_page_unresolved`; the card must say that rather than show a gap.
 */
import { describe, expect, it } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach } from 'vitest';
import { PaletteStrip, provenanceLine } from './ProductShell';

afterEach(cleanup);

describe('the proposed palette', () => {
  it('renders each swatch as a colour a person can see', () => {
    render(<PaletteStrip swatches={[
      { name: 'Abyssal Violet', hex: '#1A0B2E', role: 'base' },
      { name: 'Lure Yellow', hex: '#FFD700', role: 'targetable weak points' },
    ]} />);

    const strip = screen.getByLabelText('Proposed palette');
    const violet = within(strip).getByLabelText('Abyssal Violet #1A0B2E, base');
    expect(violet.style.backgroundColor.toUpperCase()).toBe('#1A0B2E');
    expect(within(strip).getByText('Lure Yellow')).toBeTruthy();
    expect(within(strip).getByText('#FFD700')).toBeTruthy();
  });

  it('names what each colour is for, because that is the decision', () => {
    render(<PaletteStrip swatches={[{ name: 'Lure Yellow', hex: '#FFD700', role: 'weak points' }]} />);

    expect(screen.getByText('weak points')).toBeTruthy();
  });

  it('renders nothing at all when no palette was proposed', () => {
    const { container } = render(<PaletteStrip swatches={[]} />);

    expect(container.firstChild).toBeNull();
  });
});

describe('provenance for a result whose original page was never resolved', () => {
  it('says so plainly instead of leaving a gap', () => {
    expect(provenanceLine({
      creator: '', date: '', domain: '', culture: '', source: 'Google Images',
      provenance: { original_page_unresolved: true },
    })).toBe('Discovered via Google Images — original source unresolved');
  });

  it('prefers the label the page actually printed when there is one', () => {
    expect(provenanceLine({
      creator: '', date: '', domain: 'Monterey Bay Aquarium', culture: '',
      source: 'Google Images', provenance: { original_page_unresolved: true },
    })).toBe('Monterey Bay Aquarium');
  });

  it('leaves an ordinary catalogued reference exactly as it was', () => {
    expect(provenanceLine({
      creator: 'A real maker', date: '1962', domain: 'poster', culture: 'Poland',
      source: 'Wikimedia Commons',
    })).toBe('A real maker · 1962 · poster · Poland');
  });
});
