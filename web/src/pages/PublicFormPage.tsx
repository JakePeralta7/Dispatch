import {
  Alert,
  Button,
  ErrorSummary,
  type ErrorSummaryItem,
  Field,
  FirstRunShell,
  Input,
  Skeleton,
} from '@ui';
import { type FormEvent, useEffect, useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { errorMessage, toErrorSummaryItems } from '../api/errors';
import { usePublicForm, useSubmitPublicForm } from '../api/hooks';
import type { FormAnswerInput } from '../api/types';
import {
  AnswerField,
  type Answers,
  type AnswerValue,
  answerPayload,
  hasAnswer,
  initialValue,
} from '../components/forms/AnswerField';

const MAX_FILES = 5;

/**
 * Public intake page (E12): the capability token in the URL is the only
 * authorization. It renders exactly what the sanitized public endpoint
 * returns -- no project, member or task data -- as plain text through React,
 * and posts answers plus optional files as multipart to the one CSRF-exempt
 * route. A closed/revoked/expired link is an indistinguishable 404.
 */
export function PublicFormPage() {
  const { token } = useParams();
  const form = usePublicForm(token);
  const submit = useSubmitPublicForm(token ?? '');
  const [answers, setAnswers] = useState<Answers>({});
  const [files, setFiles] = useState<File[]>([]);
  const [honeypot, setHoneypot] = useState('');
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);
  const [confirmation, setConfirmation] = useState<{
    message: string;
    redirect: string | null;
  } | null>(null);

  const fields = useMemo(() => form.data?.fields ?? [], [form.data]);

  useEffect(() => {
    if (fields.length === 0) return;
    setAnswers((current) => {
      const next: Answers = { ...current };
      for (const field of fields) {
        if (!(field.id in next)) next[field.id] = initialValue(field);
      }
      return next;
    });
  }, [fields]);

  const setAnswer = (fieldId: number, value: AnswerValue) => {
    setAnswers((current) => ({ ...current, [fieldId]: value }));
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    setErrors([]);
    const values: FormAnswerInput[] = [];
    const local: ErrorSummaryItem[] = [];
    for (const field of fields) {
      const value = answers[field.id];
      if (field.is_required && !hasAnswer(value)) {
        local.push({
          fieldId: `public-form-field-${field.id}`,
          message: `${field.label} is required.`,
        });
        continue;
      }
      if (hasAnswer(value)) {
        values.push({ field_id: field.id, value: answerPayload(field, value) });
      }
    }
    if (local.length > 0) {
      setErrors(local);
      return;
    }
    submit.mutate(
      { values, files, honeypot },
      {
        onSuccess: (result) =>
          setConfirmation({
            message: result.confirmation_message,
            redirect: result.redirect_url ?? null,
          }),
        onError: (error) => setErrors(toErrorSummaryItems(error)),
      },
    );
  };

  if (form.isLoading) {
    return (
      <FirstRunShell appName="Dispatch" title="Loading form">
        <Skeleton lines={4} />
      </FirstRunShell>
    );
  }
  if (form.isError || !form.data) {
    return (
      <FirstRunShell appName="Dispatch" title="Form unavailable">
        <Alert variant="warning" role="alert">
          <p className="font-medium">This form is unavailable.</p>
          <p className="mt-1 text-sm">
            The link may have been revoked or expired, or the form is no longer accepting
            submissions. Ask the person who shared it for a current link.
          </p>
        </Alert>
      </FirstRunShell>
    );
  }

  if (confirmation) {
    return (
      <FirstRunShell appName="Dispatch" title={form.data.name}>
        <Alert variant="success" role="status">
          <p className="font-medium">{confirmation.message}</p>
        </Alert>
        {confirmation.redirect ? (
          <p className="mt-4">
            <Button asChild className="touch-target w-full">
              {/* noreferrer keeps the capability token out of the target's logs. */}
              <a href={confirmation.redirect} rel="noreferrer">
                Continue
              </a>
            </Button>
          </p>
        ) : null}
      </FirstRunShell>
    );
  }

  return (
    <FirstRunShell
      appName="Dispatch"
      title={form.data.name}
      errorRegion={<ErrorSummary errors={errors} documentTitle={form.data.name} />}
    >
      {form.data.description ? (
        <p className="mb-4 text-sm text-fg-muted">{form.data.description}</p>
      ) : null}
      <form onSubmit={handleSubmit} className="space-y-5" noValidate>
        {fields.map((field) => (
          <AnswerField
            key={field.id}
            field={field}
            value={answers[field.id]}
            onChange={(value) => setAnswer(field.id, value)}
          />
        ))}

        <Field
          id="public-form-files"
          label="Attachments"
          hint={`Optional; up to ${MAX_FILES} files, each within the instance's upload limit.`}
        >
          <Input
            id="public-form-files"
            type="file"
            multiple
            onChange={(event) => setFiles(Array.from(event.target.files ?? []).slice(0, MAX_FILES))}
          />
        </Field>

        {/* Honeypot: hidden from people and assistive tech, irresistible to bots. */}
        <div className="sr-only" aria-hidden="true">
          <label htmlFor="public-form-website">Leave this field empty</label>
          <input
            id="public-form-website"
            name="website"
            tabIndex={-1}
            autoComplete="off"
            value={honeypot}
            onChange={(event) => setHoneypot(event.target.value)}
          />
        </div>

        {submit.isError ? (
          <Alert variant="danger" role="alert">
            <p>{errorMessage(submit.error, 'Could not submit the form.')}</p>
          </Alert>
        ) : null}

        <Button
          type="submit"
          className="touch-target w-full"
          loading={submit.isPending}
          disabled={submit.isPending}
        >
          Submit
        </Button>
      </form>
    </FirstRunShell>
  );
}
