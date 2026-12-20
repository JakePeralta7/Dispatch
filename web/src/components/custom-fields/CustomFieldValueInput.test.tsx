import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { CustomFieldRead } from '../../api/hooks';
import { CustomFieldValueInput } from './CustomFieldValueInput';

function makeField(overrides: Partial<CustomFieldRead>): CustomFieldRead {
  return {
    id: 5,
    workspace_id: 1,
    name: 'Field',
    field_type: 'text',
    description: null,
    options: [],
    is_archived: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

describe('CustomFieldValueInput', () => {
  it('commits text on blur, not on every keystroke', () => {
    const onCommit = vi.fn();
    render(
      <CustomFieldValueInput
        field={makeField({ name: 'Notes' })}
        required
        value={null}
        readOnly={false}
        onCommit={onCommit}
      />,
    );
    const input = screen.getByLabelText('Notes *');
    fireEvent.change(input, { target: { value: 'hello' } });
    expect(onCommit).not.toHaveBeenCalled();
    fireEvent.blur(input);
    expect(onCommit).toHaveBeenCalledWith('hello');
  });

  it('parses number drafts and clears empty ones to null', () => {
    const onCommit = vi.fn();
    const { rerender } = render(
      <CustomFieldValueInput
        field={makeField({ field_type: 'number', name: 'Points' })}
        required={false}
        value={null}
        readOnly={false}
        onCommit={onCommit}
      />,
    );
    const input = screen.getByLabelText('Points');
    fireEvent.change(input, { target: { value: '42' } });
    fireEvent.blur(input);
    expect(onCommit).toHaveBeenLastCalledWith(42);

    rerender(
      <CustomFieldValueInput
        field={makeField({ field_type: 'number', name: 'Points' })}
        required={false}
        value={42}
        readOnly={false}
        onCommit={onCommit}
      />,
    );
    fireEvent.change(screen.getByLabelText('Points'), { target: { value: '' } });
    fireEvent.blur(screen.getByLabelText('Points'));
    expect(onCommit).toHaveBeenLastCalledWith(null);
  });

  it('commits single selects immediately and clears to null', () => {
    const onCommit = vi.fn();
    render(
      <CustomFieldValueInput
        field={makeField({
          name: 'Environment',
          field_type: 'single_select',
          options: [{ id: 'prod', label: 'Production', color: null }],
        })}
        required={false}
        value={null}
        readOnly={false}
        onCommit={onCommit}
      />,
    );
    const select = screen.getByLabelText('Environment');
    fireEvent.change(select, { target: { value: 'prod' } });
    expect(onCommit).toHaveBeenLastCalledWith('prod');
    fireEvent.change(select, { target: { value: '' } });
    expect(onCommit).toHaveBeenLastCalledWith(null);
  });

  it('toggles checkboxes and renders read-only text instead of a disabled choice', () => {
    const onCommit = vi.fn();
    const field = makeField({ field_type: 'checkbox', name: 'Done' });
    const { rerender } = render(
      <CustomFieldValueInput
        field={field}
        required={false}
        value={false}
        readOnly={false}
        onCommit={onCommit}
      />,
    );
    fireEvent.click(screen.getByLabelText('Done'));
    expect(onCommit).toHaveBeenCalledWith(true);

    rerender(
      <CustomFieldValueInput
        field={field}
        required={false}
        value={true}
        readOnly
        onCommit={onCommit}
      />,
    );
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.getByText('Yes')).toBeInTheDocument();
  });

  it('disables text inputs when read-only', () => {
    render(
      <CustomFieldValueInput
        field={makeField({ name: 'Notes' })}
        required={false}
        value="saved"
        readOnly
        onCommit={() => undefined}
      />,
    );
    expect(screen.getByLabelText('Notes')).toBeDisabled();
    expect(screen.getByLabelText('Notes')).toHaveValue('saved');
  });
});
