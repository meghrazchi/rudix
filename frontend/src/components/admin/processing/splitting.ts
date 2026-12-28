import type {
  ChunkingProfile,
  ChunkingProfileConfigInput,
} from "@/lib/schemas/chunking-profiles";

/** The fields of the form; numbers as typed. */
export type SplittingDraft = {
  name: string;
  strategy: string;
  size: string;
  overlap: string;
  language: string;
  minimum: string;
  isDefault: boolean;
};

export function toDraft(
  profile: ChunkingProfile | null,
  fallback: ChunkingProfileConfigInput,
  defaults: Pick<SplittingDraft, "name" | "isDefault">,
): SplittingDraft {
  const config = profile?.config ?? fallback;
  return {
    name: profile?.name ?? defaults.name,
    strategy: config.strategy,
    size: String(config.chunk_size_tokens),
    overlap: String(config.chunk_overlap_tokens),
    language: config.language ?? "",
    minimum: config.min_tokens?.toString() ?? "",
    isDefault: profile?.is_default ?? defaults.isDefault,
  };
}

const isNumber = (value: string, min: number, max: number) =>
  /^\d+$/.test(value) && Number(value) >= min && Number(value) <= max;

export type SplittingField = "name" | "size" | "overlap" | "minimum";

/** Fields that do not hold; the message key is the name of the field. */
export function wrongFields(draft: SplittingDraft): Set<SplittingField> {
  const wrong = new Set<SplittingField>();
  if (!draft.name.trim() || draft.name.trim().length > 100) wrong.add("name");
  if (!isNumber(draft.size, 100, 4000)) wrong.add("size");
  if (
    !isNumber(draft.overlap, 0, 2000) ||
    Number(draft.overlap) >= Number(draft.size)
  ) {
    wrong.add("overlap");
  }
  if (draft.minimum && !isNumber(draft.minimum, 1, 500)) wrong.add("minimum");
  return wrong;
}

/** Options set on the server stay as they are. */
export function toConfig(
  draft: SplittingDraft,
  options: ChunkingProfileConfigInput["strategy_options"],
): ChunkingProfileConfigInput {
  return {
    strategy: draft.strategy,
    chunk_size_tokens: Number(draft.size),
    chunk_overlap_tokens: Number(draft.overlap),
    language: draft.language.trim() || null,
    min_tokens: draft.minimum ? Number(draft.minimum) : null,
    strategy_options: options,
  };
}
