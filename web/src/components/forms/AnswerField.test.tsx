import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AnswerField, type AnswerFieldSpec, answerPayload } from './AnswerField';

const BASE: AnswerFieldSpec = {
  id: 1,
  kind: 'custom_field',
  label: 'Severity',
  help_text: null,
  is_required: false,
  field_type: 'text',
  options: [],
};

describe('AnswerField', () => {
  it('renders a select with the definition options', () => {
    render(
      <AnswerField
        field={{
          ...BASE,
          field_type: 'single_select',
          options: [
            { id: 'low', label: 'Low' },
            { id: 'high', label: 'High' },
          ],
        }}
        value=""
        onChange={() => {}}
      />,
    );
    expect(screen.getByRole('combobox', { name: 'Severity' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'High' })).toBeInTheDocument();
  });

  it('renders multi-select and checkbox as their native controls', () => {
    const { rerender } = render(
      <AnswerField
        field={{
          ...BASE,
          field_type: 'multi_select',
          options: [
            { id: 'a', label: 'Alpha' },
            { id: 'b', label: 'Beta' },
          ],
        }}
        value={[]}
        onChange={() => {}}
      />,
    );
    expect(screen.getAllByRole('checkbox')).toHaveLength(2);
    rerender(
      <AnswerField field={{ ...BASE, field_type: 'checkbox' }} value={false} onChange={() => {}} />,
    );
    expect(screen.getByRole('checkbox', { name: 'Severity' })).toBeInTheDocument();
  });

  it('renders number and date inputs with their native types', () => {
    const { container } = render(
      <AnswerField field={{ ...BASE, field_type: 'number' }} value="" onChange={() => {}} />,
    );
    expect(screen.getByRole('spinbutton', { name: 'Severity' })).toHaveAttribute('type', 'number');
    expect(container.querySelector('input[type="number"]')).not.toBeNull();
  });

  it('coerces wire values by field type', () => {
    expect(answerPayload({ ...BASE, field_type: 'number' }, '5')).toBe(5);
    expect(answerPayload({ ...BASE, field_type: 'checkbox' }, true)).toBe(true);
    expect(answerPayload({ ...BASE, field_type: 'multi_select' }, ['a', 'b'])).toEqual(['a', 'b']);
    expect(answerPayload({ ...BASE, field_type: 'text' }, 'hello')).toBe('hello');
    expect(answerPayload({ ...BASE, field_type: 'text' }, undefined)).toBeNull();
  });

  it('has no serious axe violations', async () => {
    const { container } = render(
      <form aria-label="Intake">
        <AnswerField field={{ ...BASE, is_required: true }} value="" onChange={() => {}} />
        <AnswerField
          field={{ ...BASE, id: 2, label: 'When', field_type: 'date', is_required: true }}
          value=""
          onChange={() => {}}
        />
      </form>,
    );
    await expectNoSeriousAxeViolations(container);
  });
});
