export type InterviewExpressionKind =
  | "self_introduction"
  | "project_story"
  | "behavioral_answer";

export type InterviewExpressionProfileSource = {
  origin: "profile";
  label: string;
  excerpt: string;
};

export type InterviewExpressionAnswerSource = {
  origin: "answer";
  label: string;
  excerpt: string;
};

export type InterviewExpressionSource =
  | InterviewExpressionProfileSource
  | InterviewExpressionAnswerSource;

export type InterviewExpressionRequirement = {
  line: number;
  text: string;
};

type InterviewExpressionOutlineBase = {
  prompts: string[];
};

export type SelfIntroductionOutline = InterviewExpressionOutlineBase & {
  kind: "self_introduction";
  source?: InterviewExpressionProfileSource;
  requirement?: never;
};

export type ProjectStoryOutline = InterviewExpressionOutlineBase & {
  kind: "project_story";
  source?: InterviewExpressionProfileSource;
  requirement?: never;
};

export type BehavioralAnswerOutline = InterviewExpressionOutlineBase & {
  kind: "behavioral_answer";
  source?: InterviewExpressionAnswerSource;
  requirement: InterviewExpressionRequirement;
};

export type InterviewExpressionOutline =
  | SelfIntroductionOutline
  | ProjectStoryOutline
  | BehavioralAnswerOutline;

export type InterviewExpressions = {
  schema_version: "interview-expression-outlines-v1";
  role_title: string;
  outlines: [
    SelfIntroductionOutline,
    ProjectStoryOutline,
    BehavioralAnswerOutline,
  ];
};

export const INTERVIEW_EXPRESSION_LIMITS = {
  roleTitle: 120,
  prompt: 500,
  sourceLabel: 160,
  sourceExcerpt: 500,
  requirementText: 12000,
} as const;

const KINDS: InterviewExpressions["outlines"][number]["kind"][] = [
  "self_introduction",
  "project_story",
  "behavioral_answer",
];

const ROOT_KEYS = new Set(["schema_version", "role_title", "outlines"]);
const SOURCE_KEYS = new Set(["origin", "label", "excerpt"]);
const REQUIREMENT_KEYS = new Set(["line", "text"]);

function record(value: unknown, error: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error(error);
  return value as Record<string, unknown>;
}

function hasOnlyKeys(data: Record<string, unknown>, allowed: ReadonlySet<string>, error: string): void {
  if (Reflect.ownKeys(data).some((key) => typeof key !== "string" || !allowed.has(key))) {
    throw new Error(error);
  }
}

function hasOwn(data: Record<string, unknown>, key: string): boolean {
  return Object.prototype.hasOwnProperty.call(data, key);
}

function text(value: unknown, max: number, error: string): string {
  if (typeof value !== "string" || !value.trim() ||
      (value.length > max && Array.from(value).length > max) || value.includes("\0")) {
    throw new Error(error);
  }
  return value;
}

function source(value: unknown): InterviewExpressionSource {
  const data = record(value, "Invalid interview expression source");
  hasOnlyKeys(data, SOURCE_KEYS, "Invalid interview expression source");
  if (data.origin !== "profile" && data.origin !== "answer") {
    throw new Error("Invalid interview expression source");
  }
  return {
    origin: data.origin,
    label: text(
      data.label,
      INTERVIEW_EXPRESSION_LIMITS.sourceLabel,
      "Invalid interview expression source",
    ),
    excerpt: text(
      data.excerpt,
      INTERVIEW_EXPRESSION_LIMITS.sourceExcerpt,
      "Invalid interview expression source",
    ),
  };
}

function requirement(value: unknown): InterviewExpressionRequirement {
  const data = record(value, "Invalid interview expression requirement");
  hasOnlyKeys(data, REQUIREMENT_KEYS, "Invalid interview expression requirement");
  if (!Number.isSafeInteger(data.line) || (data.line as number) < 1) {
    throw new Error("Invalid interview expression requirement");
  }
  return {
    line: data.line as number,
    text: text(
      data.text,
      INTERVIEW_EXPRESSION_LIMITS.requirementText,
      "Invalid interview expression requirement",
    ),
  };
}

function prompts(value: unknown): string[] {
  if (!Array.isArray(value) || value.length === 0 || value.length > 3) {
    throw new Error("Invalid interview expression outline");
  }
  return Array.from(value, (item) =>
    text(item, INTERVIEW_EXPRESSION_LIMITS.prompt, "Invalid interview expression outline"));
}

function outline(
  value: unknown,
  kind: InterviewExpressionKind,
  allowedRequirements?: readonly InterviewExpressionRequirement[],
): InterviewExpressionOutline {
  const data = record(value, "Invalid interview expression outline");
  const allowedKeys = new Set(["kind", "prompts", "source"]);
  if (kind === "behavioral_answer") allowedKeys.add("requirement");
  hasOnlyKeys(data, allowedKeys, "Invalid interview expression outline");
  if (data.kind !== kind) throw new Error("Invalid interview expression outline");

  const parsedPrompts = prompts(data.prompts);
  const parsedSource = hasOwn(data, "source") ? source(data.source) : undefined;
  const parsedRequirement = hasOwn(data, "requirement") ? requirement(data.requirement) : undefined;

  if (kind !== "behavioral_answer") {
    if (parsedRequirement) throw new Error("Invalid interview expression requirement");
    if (parsedSource && parsedSource.origin !== "profile") {
      throw new Error("Invalid profile expression source");
    }
    return {
      kind,
      prompts: parsedPrompts,
      ...(parsedSource?.origin === "profile" ? { source: parsedSource } : {}),
    };
  }

  if (!parsedRequirement) throw new Error("Invalid interview expression requirement");
  if (
    allowedRequirements
    && !allowedRequirements.some(
      (item) => item.line === parsedRequirement.line && item.text === parsedRequirement.text,
    )
  ) {
    throw new Error("Invalid interview expression requirement");
  }
  if (parsedSource && parsedSource.origin !== "answer") {
    throw new Error("Invalid behavioral answer source");
  }
  return {
    kind,
    prompts: parsedPrompts,
    ...(parsedSource?.origin === "answer" ? { source: parsedSource } : {}),
    requirement: parsedRequirement,
  };
}

export function parseInterviewExpressions(
  value: unknown,
  allowedRequirements?: readonly InterviewExpressionRequirement[],
): InterviewExpressions {
  const data = record(value, "Invalid interview expressions");
  hasOnlyKeys(data, ROOT_KEYS, "Invalid interview expressions");
  if (
    data.schema_version !== "interview-expression-outlines-v1"
    || !Array.isArray(data.outlines)
    || data.outlines.length !== KINDS.length
  ) {
    throw new Error("Invalid interview expressions");
  }

  return {
    schema_version: "interview-expression-outlines-v1",
    role_title: text(
      data.role_title,
      INTERVIEW_EXPRESSION_LIMITS.roleTitle,
      "Invalid interview expressions",
    ),
    outlines: [
      outline(data.outlines[0], KINDS[0], allowedRequirements) as SelfIntroductionOutline,
      outline(data.outlines[1], KINDS[1], allowedRequirements) as ProjectStoryOutline,
      outline(data.outlines[2], KINDS[2], allowedRequirements) as BehavioralAnswerOutline,
    ],
  };
}
