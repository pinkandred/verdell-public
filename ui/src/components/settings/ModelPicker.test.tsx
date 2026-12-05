import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ModelPicker } from './ModelPicker';

const catalog = [
  { id: 'openrouter/free', name: 'Free Models Router', price_kind: 'free' as const, router: true },
  { id: 'vendor/alpha', name: 'Alpha Pro', price_kind: 'paid' as const, context_length: 131072,
    input_modalities: ['text', 'image'], output_modalities: ['text'], supported_parameters: ['tools'] },
  { id: 'vendor/alpha:free', name: 'Alpha Pro (free)', price_kind: 'free' as const, context_length: 32768 },
];

describe('ModelPicker', () => {
  it('searches the live catalog, shows metadata, and keeps manual ids possible', () => {
    const onChange = vi.fn();
    render(<ModelPicker value="" onChange={onChange} models={catalog} ariaLabel="Model" inputAriaLabel="Model id" />);
    const field = screen.getByRole('combobox', { name: 'Model' });
    fireEvent.focus(field);
    expect(screen.getByText('Router — model varies per call')).toBeTruthy();
    expect(screen.getByText(/Supports: tools/)).toBeTruthy();
    fireEvent.change(field, { target: { value: 'not/in-catalog' } });
    fireEvent.click(screen.getByRole('option', { name: /not\/in-catalog/ }));
    expect(onChange).toHaveBeenCalledWith('not/in-catalog');
  });

  it('leaves the free variant as a separate selectable row', () => {
    render(<ModelPicker value="" onChange={vi.fn()} models={catalog} ariaLabel="Model" inputAriaLabel="Model id" />);
    fireEvent.focus(screen.getByRole('combobox', { name: 'Model' }));
    expect(screen.getByText('Alpha Pro')).toBeTruthy();
    expect(screen.getByText('Alpha Pro (free)')).toBeTruthy();
  });
});
