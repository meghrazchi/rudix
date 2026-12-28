import { z } from "zod";

import type { PickedDocument } from "@/components/evaluations/shared/DocumentPicker";
import type {
  CreateEvaluationQuestionRequest,
  EvaluationQuestionResponse,
  UpdateEvaluationQuestionRequest,
} from "@/lib/api/evaluations";

export const LANGUAGES = ["en", "de", "es", "fr"] as const;
export const LEVELS = ["easy", "medium", "hard"] as const;
export const BEHAVIORS = ["answer", "refuse", "clarify"] as const;

const language = z.enum(["", ...LANGUAGES]);

export const questionSchema = z.object({
  question: z.string().trim().min(1, "required").max(8000, "tooLong"),
  answer: z.string().trim().max(8000, "tooLong"),
  document: z.array(z.object({ id: z.string(), name: z.string() })),
  page: z
    .string()
    .trim()
    .refine(
      (value) => value === "" || /^[1-9]\d{0,5}$/.test(value),
      "wholeNumber",
    ),
  behavior: z.enum(["", ...BEHAVIORS]),
  difficulty: z.enum(["", ...LEVELS]),
  tags: z.string().max(2000, "tooLong"),
  questionLanguage: language,
  answerLanguage: language,
  sourceLanguage: language,
});

export type QuestionForm = z.infer<typeof questionSchema>;

/** The value when the form knows it, otherwise "not chosen". */
function known<T extends string>(
  options: readonly T[],
  value: string | null | undefined,
): T | "" {
  return options.find((option) => option === value) ?? "";
}

export function questionDefaults(
  question: EvaluationQuestionResponse | undefined,
  documentName: string,
): QuestionForm {
  const document: PickedDocument[] = question?.expected_document_id
    ? [{ id: question.expected_document_id, name: documentName }]
    : [];
  return {
    question: question?.question ?? "",
    answer: question?.expected_answer ?? "",
    document,
    page: question?.expected_page_number
      ? String(question.expected_page_number)
      : "",
    behavior: known(BEHAVIORS, question?.expected_behavior),
    difficulty: known(LEVELS, question?.difficulty),
    tags: (question?.tags ?? []).join(", "),
    questionLanguage: known(LANGUAGES, question?.question_language),
    answerLanguage: known(LANGUAGES, question?.expected_answer_language),
    sourceLanguage: known(LANGUAGES, question?.source_language),
  };
}

function tagsOf(text: string): string[] {
  return [
    ...new Set(
      text
        .split(",")
        .map((tag) => tag.trim())
        .filter(Boolean),
    ),
  ];
}

/** Only fields with a value; the server fills in the rest. */
export function toQuestion(
  form: QuestionForm,
): CreateEvaluationQuestionRequest {
  return {
    question: form.question,
    tags: tagsOf(form.tags),
    ...(form.answer ? { expected_answer: form.answer } : {}),
    ...(form.document[0] ? { expected_document_id: form.document[0].id } : {}),
    ...(form.page ? { expected_page_number: Number(form.page) } : {}),
    ...(form.behavior ? { expected_behavior: form.behavior } : {}),
    ...(form.difficulty ? { difficulty: form.difficulty } : {}),
    ...(form.questionLanguage
      ? { question_language: form.questionLanguage }
      : {}),
    ...(form.answerLanguage
      ? { expected_answer_language: form.answerLanguage }
      : {}),
    ...(form.sourceLanguage ? { source_language: form.sourceLanguage } : {}),
  };
}

/** For a change, an empty text removes the answer or the document. */
export function toQuestionUpdate(
  form: QuestionForm,
): UpdateEvaluationQuestionRequest {
  return {
    ...toQuestion(form),
    expected_answer: form.answer,
    expected_document_id: form.document[0]?.id ?? "",
  };
}
