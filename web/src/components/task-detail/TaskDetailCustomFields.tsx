/**
 * The project's enabled custom fields inside the task detail slideover.
 * Fetches the project field list itself (the detail read only carries
 * values), renders one type-appropriate editor per field, and forwards
 * canonical values to the shell's versioned patch plumbing. Required
 * fields are checked before any request; API/version errors stay with the
 * shell (toast / ConflictPanel).
 */
import { toast } from 'sonner';
import {
  type TaskDetailRead,
  type TaskPatchPayload,
  useProjectCustomFields,
} from '../../api/hooks';
import {
  customFieldValuesEqual,
  isEmptyCustomFieldValue,
  taskCustomFieldValue,
} from '../../features/custom-fields';
import { CustomFieldValueInput } from '../custom-fields/CustomFieldValueInput';
import { Section } from './Section';

export interface TaskDetailCustomFieldsProps {
  detail: TaskDetailRead;
  readOnly: boolean;
  patchDetail: (partial: TaskPatchPayload, callbacks?: { onSuccess?: () => void }) => void;
}

export function TaskDetailCustomFields({
  detail,
  readOnly,
  patchDetail,
}: TaskDetailCustomFieldsProps) {
  const fieldsQuery = useProjectCustomFields(detail.project_id);
  const fields = fieldsQuery.data?.items ?? [];
  // A failed field-list load must not break the rest of the detail surface;
  // the values simply stay hidden until the query succeeds.
  if (fields.length === 0) return null;

  const commit = (
    fieldId: number,
    fieldName: string,
    fieldType: Parameters<typeof isEmptyCustomFieldValue>[0],
    required: boolean,
    value: unknown,
  ) => {
    if (required && isEmptyCustomFieldValue(fieldType, value)) {
      toast.error(`${fieldName} is required.`);
      return;
    }
    const current = taskCustomFieldValue(detail, fieldId);
    if (customFieldValuesEqual(current, value)) return;
    patchDetail({ custom_field_values: [{ field_id: fieldId, value: value ?? null }] });
  };

  return (
    <Section title="Custom fields">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {fields.map((projectField) => (
          <CustomFieldValueInput
            key={projectField.field.id}
            field={projectField.field}
            required={projectField.is_required}
            value={taskCustomFieldValue(detail, projectField.field.id)}
            readOnly={readOnly}
            onCommit={(value) =>
              commit(
                projectField.field.id,
                projectField.field.name,
                projectField.field.field_type,
                projectField.is_required,
                value,
              )
            }
          />
        ))}
      </div>
    </Section>
  );
}
