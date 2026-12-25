"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import { ErrorState } from "@/components/states/ErrorState";
import {
  createMetadataField,
  deleteMetadataField,
  listMetadataFields,
  updateMetadataField,
  type CreateMetadataFieldRequest,
  type MetadataFieldResponse,
  type MetadataFieldType,
  type UpdateMetadataFieldRequest,
} from "@/lib/api/metadata";
import { getApiErrorMessage } from "@/lib/api/errors";
import { invalidateAfterMutation, queryKeys } from "@/lib/api/query";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";
import { usePermissions } from "@/lib/use-permissions";

const FIELD_TYPES: { value: MetadataFieldType; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "select", label: "Single Select" },
  { value: "multi_select", label: "Multi Select" },
  { value: "date", label: "Date" },
  { value: "boolean", label: "Boolean" },
  { value: "number", label: "Number" },
];

const FIELD_TYPE_LABELS: Record<MetadataFieldType, string> = {
  text: "Text",
  select: "Select",
  multi_select: "Multi Select",
  date: "Date",
  boolean: "Boolean",
  number: "Number",
};

type PanelState =
  | { kind: "idle" }
  | { kind: "create" }
  | { kind: "edit"; field: MetadataFieldResponse };

const QUERY_KEY_FIELDS = queryKeys.metadata.fields();

function FieldTypeChip({ type }: { type: MetadataFieldType }) {
  return (
    <span className="bg-app-subtle text-app-accent rounded px-2 py-0.5 text-[13px] font-medium">
      {FIELD_TYPE_LABELS[type]}
    </span>
  );
}

function FieldForm({
  initial,
  onSubmit,
  onCancel,
  isPending,
  error,
}: {
  initial?: MetadataFieldResponse;
  onSubmit: (values: CreateMetadataFieldRequest) => void;
  onCancel: () => void;
  isPending: boolean;
  error: string | null;
}) {
  const isEdit = !!initial;
  const [name, setName] = useState(initial?.name ?? "");
  const [displayName, setDisplayName] = useState(initial?.display_name ?? "");
  const [fieldType, setFieldType] = useState<MetadataFieldType>(
    initial?.field_type ?? "text",
  );
  const [allowedValuesRaw, setAllowedValuesRaw] = useState(
    initial?.allowed_values ? initial.allowed_values.join(", ") : "",
  );
  const [isRequired, setIsRequired] = useState(initial?.is_required ?? false);
  const [isFilterable, setIsFilterable] = useState(
    initial?.is_filterable ?? true,
  );
  const [description, setDescription] = useState(initial?.description ?? "");
  const [sortOrder, setSortOrder] = useState(String(initial?.sort_order ?? 0));

  const needsAllowed = fieldType === "select" || fieldType === "multi_select";

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const allowed = needsAllowed
      ? allowedValuesRaw
          .split(",")
          .map((v) => v.trim())
          .filter(Boolean)
      : undefined;
    onSubmit({
      name: name.trim(),
      display_name: displayName.trim(),
      field_type: fieldType,
      allowed_values: allowed ?? null,
      is_required: isRequired,
      is_filterable: isFilterable,
      description: description.trim() || null,
      sort_order: parseInt(sortOrder, 10) || 0,
    });
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-4">
        <div className="flex flex-col gap-1">
          <label className="text-app-ink-muted text-[13px] font-medium">
            Field name <span className="text-app-danger">*</span>
          </label>
          <Input
            required
            disabled={isEdit}
            placeholder="e.g. department"
            pattern="^[a-z0-9_]+$"
            title="Lowercase letters, digits, and underscores only"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          {!isEdit && (
            <span className="text-app-ink-subtle text-[13px]">
              Lowercase letters, digits, underscores only. Cannot be changed
              later.
            </span>
          )}
        </div>
        <div className="flex flex-col gap-1">
          <label className="text-app-ink-muted text-[13px] font-medium">
            Display name <span className="text-app-danger">*</span>
          </label>
          <Input
            required
            placeholder="e.g. Department"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
        </div>
      </div>

      <div className="flex flex-col gap-1">
        <label className="text-app-ink-muted text-[13px] font-medium">
          Field type <span className="text-app-danger">*</span>
        </label>
        <Select
          disabled={isEdit}
          value={fieldType}
          onChange={(e) => setFieldType(e.target.value as MetadataFieldType)}
        >
          {FIELD_TYPES.map((ft) => (
            <option key={ft.value} value={ft.value}>
              {ft.label}
            </option>
          ))}
        </Select>
        {isEdit && (
          <span className="text-app-ink-subtle text-[13px]">
            Field type cannot be changed after creation.
          </span>
        )}
      </div>

      {needsAllowed && (
        <div className="flex flex-col gap-1">
          <label className="text-app-ink-muted text-[13px] font-medium">
            Allowed values <span className="text-app-danger">*</span>
          </label>
          <Input
            required
            placeholder="e.g. Engineering, Marketing, Sales"
            value={allowedValuesRaw}
            onChange={(e) => setAllowedValuesRaw(e.target.value)}
          />
          <span className="text-app-ink-subtle text-[13px]">
            Comma-separated list of allowed values.
          </span>
        </div>
      )}

      <div className="flex flex-col gap-1">
        <label className="text-app-ink-muted text-[13px] font-medium">
          Description
        </label>
        <Textarea
          rows={2}
          placeholder="Optional description for this metadata field"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </div>

      <div className="flex gap-6">
        <label className="text-app-ink flex cursor-pointer items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
            checked={isRequired}
            onChange={(e) => setIsRequired(e.target.checked)}
          />
          Required
        </label>
        <label className="text-app-ink flex cursor-pointer items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
            checked={isFilterable}
            onChange={(e) => setIsFilterable(e.target.checked)}
          />
          Filterable
        </label>
      </div>

      <div className="flex flex-col gap-1">
        <label className="text-app-ink-muted text-[13px] font-medium">
          Sort order
        </label>
        <Input
          type="number"
          min={0}
          className="w-24"
          value={sortOrder}
          onChange={(e) => setSortOrder(e.target.value)}
        />
      </div>

      {error && (
        <p className="bg-app-danger-soft text-app-danger rounded px-3 py-2 text-sm">
          {error}
        </p>
      )}

      <div className="flex justify-end gap-2">
        <Button onClick={onCancel} size="sm">
          Cancel
        </Button>
        <Button type="submit" disabled={isPending} variant="primary" size="sm">
          {isPending ? "Saving…" : isEdit ? "Save changes" : "Create field"}
        </Button>
      </div>
    </form>
  );
}

export function AdminTaxonomyPage() {
  const [panel, setPanel] = useState<PanelState>({ kind: "idle" });
  const [deleteTarget, setDeleteTarget] =
    useState<MetadataFieldResponse | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [showInactive, setShowInactive] = useState(false);

  const queryClient = useQueryClient();
  const { role } = usePermissions();

  const { data, isLoading, error } = useQuery({
    queryKey: QUERY_KEY_FIELDS,
    queryFn: () => listMetadataFields(false),
  });

  const createMutation = useMutation({
    mutationFn: (req: CreateMetadataFieldRequest) => createMetadataField(req),
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "metadata.field.create");
      setPanel({ kind: "idle" });
      setFormError(null);
    },
    onError: (err: unknown) => {
      setFormError(getApiErrorMessage(err));
    },
  });

  const updateMutation = useMutation({
    mutationFn: ({
      fieldId,
      req,
    }: {
      fieldId: string;
      req: UpdateMetadataFieldRequest;
    }) => updateMetadataField(fieldId, req),
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "metadata.field.update");
      setPanel({ kind: "idle" });
      setFormError(null);
    },
    onError: (err: unknown) => {
      setFormError(getApiErrorMessage(err));
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (fieldId: string) => deleteMetadataField(fieldId),
    onSuccess: async () => {
      await invalidateAfterMutation(queryClient, "metadata.field.delete");
      setDeleteTarget(null);
    },
    onError: (err: unknown) => {
      setFormError(getApiErrorMessage(err));
    },
  });

  if (role !== "owner" && role !== "admin") return <ForbiddenState />;
  if (isLoading) return <LoadingState />;
  if (error) {
    if (isForbiddenError(error))
      return (
        <ForbiddenState
          requestId={extractRequestIdFromError(error) ?? undefined}
        />
      );
    return <ErrorState error={error} />;
  }

  const fields = data?.items ?? [];
  const displayFields = showInactive
    ? fields
    : fields.filter((f) => f.is_active);

  function handleCreate(values: CreateMetadataFieldRequest) {
    setFormError(null);
    createMutation.mutate(values);
  }

  function handleUpdate(
    field: MetadataFieldResponse,
    values: CreateMetadataFieldRequest,
  ) {
    setFormError(null);
    updateMutation.mutate({
      fieldId: field.field_id,
      req: {
        display_name: values.display_name,
        allowed_values: values.allowed_values ?? undefined,
        is_required: values.is_required,
        is_filterable: values.is_filterable,
        description: values.description,
        sort_order: values.sort_order,
      },
    });
  }

  return (
    <div className="flex flex-col gap-6 p-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-app-ink text-xl font-semibold">
            Metadata taxonomy
          </h1>
          <p className="text-app-ink-muted mt-1 text-sm">
            Define custom metadata fields that users can attach to documents for
            filtering, retrieval, and governance.
          </p>
        </div>
        <Button
          variant="primary"
          onClick={() => {
            setFormError(null);
            setPanel({ kind: "create" });
          }}
        >
          Add field
        </Button>
      </div>

      {(panel.kind === "create" || panel.kind === "edit") && (
        <div className="border-app-border bg-app-surface rounded-lg border p-5">
          <h2 className="text-app-ink mb-4 text-sm font-semibold">
            {panel.kind === "create" ? "New metadata field" : "Edit field"}
          </h2>
          <FieldForm
            initial={panel.kind === "edit" ? panel.field : undefined}
            onSubmit={(values) => {
              if (panel.kind === "edit") {
                handleUpdate(panel.field, values);
              } else {
                handleCreate(values);
              }
            }}
            onCancel={() => {
              setPanel({ kind: "idle" });
              setFormError(null);
            }}
            isPending={createMutation.isPending || updateMutation.isPending}
            error={formError}
          />
        </div>
      )}

      <div className="flex items-center justify-between">
        <span className="text-app-ink-muted text-sm">
          {displayFields.length} field{displayFields.length !== 1 ? "s" : ""}
        </span>
        <label className="text-app-ink-muted flex cursor-pointer items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="app-focus accent-app-accent h-4 w-4 shrink-0"
            checked={showInactive}
            onChange={(e) => setShowInactive(e.target.checked)}
          />
          Show inactive
        </label>
      </div>

      {displayFields.length === 0 ? (
        <div className="border-app-border text-app-ink-subtle rounded-lg border border-dashed p-10 text-center text-sm">
          No metadata fields defined yet. Add one to get started.
        </div>
      ) : (
        <div className="border-app-border overflow-hidden rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-app-subtle">
              <tr>
                <th className="text-app-ink-muted px-4 py-2 text-start text-sm font-medium">
                  Name
                </th>
                <th className="text-app-ink-muted px-4 py-2 text-start text-sm font-medium">
                  Display name
                </th>
                <th className="text-app-ink-muted px-4 py-2 text-start text-sm font-medium">
                  Type
                </th>
                <th className="text-app-ink-muted px-4 py-2 text-start text-sm font-medium">
                  Required
                </th>
                <th className="text-app-ink-muted px-4 py-2 text-start text-sm font-medium">
                  Filterable
                </th>
                <th className="text-app-ink-muted px-4 py-2 text-start text-sm font-medium">
                  Status
                </th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-app-border divide-y">
              {displayFields.map((field) => (
                <tr key={field.field_id} className="hover:bg-app-subtle">
                  <td className="text-app-ink px-4 py-3 font-mono text-[13px]">
                    {field.name}
                  </td>
                  <td className="text-app-ink px-4 py-3">
                    {field.display_name}
                  </td>
                  <td className="px-4 py-3">
                    <FieldTypeChip type={field.field_type} />
                  </td>
                  <td className="text-app-ink-muted px-4 py-3">
                    {field.is_required ? "Yes" : "No"}
                  </td>
                  <td className="text-app-ink-muted px-4 py-3">
                    {field.is_filterable ? "Yes" : "No"}
                  </td>
                  <td className="px-4 py-3">
                    {field.is_active ? (
                      <span className="text-app-ink-muted text-[13px]">
                        Active
                      </span>
                    ) : (
                      <span className="text-app-ink-subtle text-[13px]">
                        Inactive
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex items-center justify-end gap-2">
                      <button
                        className="app-focus text-app-accent hover:bg-app-subtle rounded px-2 py-1 text-[13px]"
                        onClick={() => {
                          setFormError(null);
                          setPanel({ kind: "edit", field });
                        }}
                      >
                        Edit
                      </button>
                      <button
                        className="app-focus text-app-danger hover:bg-app-danger-soft rounded px-2 py-1 text-[13px]"
                        onClick={() => setDeleteTarget(field)}
                      >
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {deleteTarget && (
        <div className="bg-app-overlay fixed inset-0 z-50 flex items-center justify-center">
          <div className="bg-app-surface w-full max-w-sm rounded-lg p-6">
            <h2 className="text-app-ink mb-2 text-base font-semibold">
              Delete field?
            </h2>
            <p className="text-app-ink-muted mb-4 text-sm">
              This will permanently delete the{" "}
              <strong>{deleteTarget.display_name}</strong> field and all
              associated document values. This cannot be undone.
            </p>
            {formError && (
              <p className="bg-app-danger-soft text-app-danger mb-3 rounded px-3 py-2 text-sm">
                {formError}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button
                onClick={() => {
                  setDeleteTarget(null);
                  setFormError(null);
                }}
                size="sm"
              >
                Cancel
              </Button>
              <Button
                disabled={deleteMutation.isPending}
                onClick={() => deleteMutation.mutate(deleteTarget.field_id)}
                variant="danger"
                size="sm"
              >
                {deleteMutation.isPending ? "Deleting…" : "Delete"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
