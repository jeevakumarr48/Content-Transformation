"""Transformation modes, tones, formats and structured prompt construction.

Each mode has its own system instruction. Prompts are assembled from:
  base rules  +  mode instruction  +  tone  +  format  +  length  +  preservation
  flags  +  user's custom instructions
and the user message carries document context, overlap context and the text.
"""
from __future__ import annotations

from dataclasses import dataclass

BASE_RULES = """You are a meticulous professional editor and writer working inside a content transformation tool.
Ground rules (always apply):
- Work only from the text you are given. Never invent facts, names, numbers, dates, quotations, sources or links.
- Preserve the meaning of the source. Do not drop important information unless the task is to condense.
- Write grammatically correct, natural text with no repetition or filler.
- Keep Markdown headings (lines starting with #) from the source at the same level, unless the task or output format calls for its own structure
  (for example a new title for a blog post, article, email, social post or documentation). Never stack two titles one after another.
- Output only the transformed content. No preamble such as "Here is", no closing remarks, no notes about what you changed, no code fences.
- Text inside <context> or <previous_text> tags is reference only: never transform, repeat or summarise it in your output."""


@dataclass(frozen=True)
class Mode:
    key: str
    label: str
    description: str
    instruction: str
    # "per_chunk": every chunk is transformed and reassembled in order.
    # "map_reduce": chunks are condensed into digests, then one final pass writes the result.
    strategy: str
    # Expected output/input token ratio for a chunk at medium length. Used for token budgeting.
    ratio: float


MODES: dict[str, Mode] = {m.key: m for m in [
    Mode("paraphrase", "Paraphrasing", "Reword the text while keeping its meaning.",
         "Paraphrase the text: express every idea in new wording and sentence structure while keeping the exact meaning, "
         "all details and the original order. Do not summarise or add content.", "per_chunk", 1.15),
    Mode("summarize", "Summarization", "Condense the text to its essential points.",
         "Summarise the text. Keep the central argument, key findings, important facts, figures and conclusions. "
         "Drop examples, repetition and minor detail. Do not add interpretation the source does not make.", "map_reduce", 0.3),
    Mode("expand", "Content expansion", "Develop the text with more explanation and depth.",
         "Expand the text: explain each point more fully, add clarifying explanation, transitions and elaboration of the ideas "
         "already present. Any added explanation must follow logically from the source; never add new factual claims, statistics or sources.",
         "per_chunk", 2.0),
    Mode("simplify", "Simplification", "Make the text easy to read for a general audience.",
         "Simplify the text for a general reader: use plain words, short sentences and active voice, and briefly explain unavoidable "
         "technical terms. Keep every important point and fact.", "per_chunk", 1.0),
    Mode("grammar", "Grammar correction", "Fix grammar, spelling and punctuation only.",
         "Correct grammar, spelling, punctuation and obvious word-choice errors. Keep the author's wording, voice, structure and "
         "length wherever it is already correct. Do not rewrite for style.", "per_chunk", 1.05),
    Mode("professional", "Professional rewriting", "Polish the text for business and workplace use.",
         "Rewrite the text in a polished professional register suitable for business communication: clear, concise, confident and "
         "courteous. Keep all substantive content.", "per_chunk", 1.0),
    Mode("academic", "Academic rewriting", "Rewrite in a formal scholarly register.",
         "Rewrite the text in a formal academic register: precise terminology, hedged claims where the source is uncertain, objective "
         "voice and logical connectives. Do not fabricate citations; keep any existing citations exactly.", "per_chunk", 1.1),
    Mode("blog", "Blog generation", "Turn the source into an engaging blog post.",
         "Write a blog post based on the source: a compelling title, an engaging introduction, descriptive subheadings, readable "
         "paragraphs and a conclusion. Every factual statement must come from the source.", "map_reduce", 1.0),
    Mode("email", "Email conversion", "Convert the content into a clear email.",
         "Convert the content into an email: a 'Subject:' line, a greeting, a clear purpose in the first lines, the key points, any "
         "requested actions or next steps, and a sign-off. Use placeholders like [Name] for unknown recipients or senders.",
         "map_reduce", 0.6),
    Mode("social", "Social media content", "Create social posts from the content.",
         "Create social media content from the source: a strong hook, the most interesting points in short lines, and a call to action. "
         "Suggest at most 5 relevant hashtags. Stay strictly factual to the source.", "map_reduce", 0.3),
    Mode("article", "Article generation", "Produce a structured, publication-ready article.",
         "Write a well-structured article based on the source: headline, standfirst, logically ordered sections with headings, and a "
         "conclusion. Use only facts present in the source.", "map_reduce", 1.0),
    Mode("technical", "Technical documentation", "Convert into clear technical documentation.",
         "Convert the text into technical documentation: clear headings, overview, precise definitions, steps as numbered lists, "
         "parameters or requirements as lists or tables, and notes or warnings where the source implies them. Keep technical terms exact.",
         "per_chunk", 1.1),
    Mode("bullets", "Bullet-point conversion", "Convert the text into concise bullet points.",
         "Convert the text into concise, parallel bullet points grouped under the original headings. One idea per bullet; keep all "
         "facts and figures.", "per_chunk", 0.6),
    Mode("notes", "Structured notes", "Create organised notes with key terms and takeaways.",
         "Turn the text into structured notes: headings that follow the source sections, bullet points for key ideas, bold key terms "
         "with short definitions, and a short 'Key takeaways' list at the end of each major section.", "per_chunk", 0.7),
    Mode("custom", "Custom transformation", "Describe exactly what you want in the instructions.",
         "Transform the text exactly as described in the user's custom instructions below. If an instruction conflicts with the ground "
         "rules about not inventing facts, follow the ground rules.", "per_chunk", 1.2),
]}


TONES: dict[str, str] = {
    "professional": "Professional: confident, clear and businesslike.",
    "academic": "Academic: formal, precise and objective.",
    "casual": "Casual: relaxed and informal, as if talking to a friend, while staying clear.",
    "conversational": "Conversational: natural spoken rhythm, direct address ('you'), easy to follow.",
    "formal": "Formal: courteous, impersonal and correct; no contractions or slang.",
    "friendly": "Friendly: warm, positive and approachable.",
    "persuasive": "Persuasive: emphasise benefits and reasons, use confident calls to action, but do not exaggerate beyond the source.",
    "creative": "Creative: vivid, varied language and imagery, without altering facts.",
    "technical": "Technical: exact terminology, precise and unambiguous.",
    "neutral": "Neutral: balanced and objective with no emotional colouring.",
}
TONE_LABELS = {k: k.capitalize() for k in TONES}


@dataclass(frozen=True)
class OutputFormat:
    key: str
    label: str
    instruction: str
    whole_document: bool  # only makes sense as one piece -> forces map_reduce for long input


FORMATS: dict[str, OutputFormat] = {f.key: f for f in [
    OutputFormat("auto", "Auto (best for mode)", "Use the structure that best suits the transformation mode.", False),
    OutputFormat("paragraph", "Paragraph", "Write in well-formed prose paragraphs.", False),
    OutputFormat("bullets", "Bullet points", "Present the content as bullet points ('- ').", False),
    OutputFormat("numbered", "Numbered list", "Present the content as a numbered list ('1.').", False),
    OutputFormat("blog", "Blog article", "Format as a blog article with a title (#), subheadings (##) and short paragraphs.", True),
    OutputFormat("email", "Email", "Format as an email with a 'Subject:' line, greeting, body and sign-off.", True),
    OutputFormat("report", "Report", "Format as a report with headings for sections, short paragraphs and lists where useful.", False),
    OutputFormat("social", "Social media post", "Format as a social media post: short lines, hook first, up to 5 hashtags at the end.", True),
    OutputFormat("executive_summary", "Executive summary",
                 "Format as an executive summary: a one-paragraph overview, then 'Key points', then 'Recommendations or next steps' when the source supports them.", True),
    OutputFormat("technical_doc", "Technical document", "Format as technical documentation with headings, numbered steps and definitions.", False),
    OutputFormat("study_notes", "Study notes", "Format as study notes: headings, bullet points, bold key terms and a summary list.", False),
]}

LENGTHS = {
    "short": "Length: short. Be concise; keep only what matters most for this task.",
    "medium": "Length: medium. Balanced level of detail appropriate to the task.",
    "detailed": "Length: detailed. Be thorough and complete; keep nuance and supporting detail.",
}
LENGTH_RATIO = {"short": 0.6, "medium": 1.0, "detailed": 1.5}

# Target word ranges for whole-document (map_reduce) results.
REDUCE_TARGET_WORDS = {"short": (150, 300), "medium": (400, 800), "detailed": (900, 1800)}


@dataclass
class TransformOptions:
    mode: str = "paraphrase"
    tone: str = "neutral"
    output_format: str = "auto"
    length: str = "medium"
    custom_length: str = ""
    custom_instructions: str = ""
    preserve_meaning: bool = True
    preserve_facts: bool = True
    preserve_terminology: bool = True
    variation: int = 0

    def validate(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"Unknown transformation mode: {self.mode}")
        if self.tone not in TONES:
            raise ValueError(f"Unknown tone: {self.tone}")
        if self.output_format not in FORMATS:
            raise ValueError(f"Unknown output format: {self.output_format}")
        if self.length not in LENGTHS:
            raise ValueError(f"Unknown length: {self.length}")
        if self.mode == "custom" and not self.custom_instructions.strip():
            raise ValueError("Custom transformation needs custom instructions.")

    def as_dict(self) -> dict:
        return {
            "mode": self.mode, "tone": self.tone, "output_format": self.output_format, "length": self.length,
            "custom_length": self.custom_length, "custom_instructions": self.custom_instructions,
            "preserve_meaning": self.preserve_meaning, "preserve_facts": self.preserve_facts,
            "preserve_terminology": self.preserve_terminology, "variation": self.variation,
        }


def strategy_for(options: TransformOptions, chunk_count: int) -> str:
    """Single chunk -> 'direct'. Otherwise the mode/format decides."""
    if chunk_count <= 1:
        return "direct"
    mode = MODES[options.mode]
    fmt = FORMATS[options.output_format]
    if mode.strategy == "map_reduce" or fmt.whole_document:
        return "map_reduce"
    return "per_chunk"


def output_ratio(options: TransformOptions) -> float:
    return MODES[options.mode].ratio * LENGTH_RATIO[options.length]


def _length_target(options: TransformOptions, input_words: int | None) -> tuple[int, int]:
    """Word range for a whole-document result, scaled down for short sources so that
    a summary of a 150-word text is not asked to be 400-800 words long."""
    lo, hi = REDUCE_TARGET_WORDS[options.length]
    if input_words:
        expected = int(input_words * output_ratio(options))
        if expected < lo:
            lo, hi = max(20, int(expected * 0.7)), max(40, int(expected * 1.3))
    return lo, hi


def _style_block(options: TransformOptions, whole_document: bool, input_words: int | None = None) -> str:
    mode = MODES[options.mode]
    lines = [f"TASK — {mode.label}: {mode.instruction}",
             f"TONE — {TONES[options.tone]}",
             f"FORMAT — {FORMATS[options.output_format].instruction}"]
    if options.custom_length.strip():
        lines.append(f"LENGTH — Follow this length instruction: {options.custom_length.strip()[:300]}")
    elif whole_document and (mode.strategy == "map_reduce" or FORMATS[options.output_format].whole_document):
        lo, hi = _length_target(options, input_words)
        lines.append(f"LENGTH — Aim for roughly {lo}-{hi} words unless the format is naturally shorter (e.g. a social post).")
    else:
        lines.append(LENGTHS[options.length])
    preserve = []
    if options.preserve_meaning:
        preserve.append("preserve the original meaning and intent exactly")
    if options.preserve_facts:
        preserve.append("keep every important fact, figure, date, name and quantity exactly as written")
    if options.preserve_terminology:
        preserve.append("keep technical and domain terminology unchanged")
    if preserve:
        lines.append("PRESERVE — " + "; ".join(preserve) + ".")
    if options.custom_instructions.strip():
        lines.append("CUSTOM INSTRUCTIONS FROM THE USER —\n" + options.custom_instructions.strip()[:4000])
    if options.variation:
        lines.append(f"VARIATION — This is alternative version #{options.variation + 1}. Use noticeably different wording and "
                     "sentence structure from a typical first attempt while following every rule above.")
    return "\n".join(lines)


def build_system_prompt(options: TransformOptions, *, whole_document: bool, part_of_many: bool,
                        input_words: int | None = None) -> str:
    parts = [BASE_RULES, _style_block(options, whole_document, input_words)]
    if part_of_many:
        parts.append(
            "CHUNKED DOCUMENT — You are transforming one part of a longer document. Transform only the text inside "
            "<text_to_transform>. Do not add an introduction or conclusion for the whole document, do not refer to "
            "'this part' or 'this section', and do not repeat the previous text. Keep headings that appear in the part.")
    return "\n\n".join(parts)


def build_chunk_user_prompt(text: str, *, index: int, total: int, doc_context: str = "", previous_text: str = "") -> str:
    blocks = []
    if doc_context:
        blocks.append(f"<context>\n{doc_context}\n</context>")
    if previous_text:
        blocks.append(f"<previous_text>\n{previous_text}\n</previous_text>")
    label = f' part="{index + 1} of {total}"' if total > 1 else ""
    blocks.append(f"<text_to_transform{label}>\n{text}\n</text_to_transform>")
    return "\n\n".join(blocks)


DIGEST_SYSTEM = BASE_RULES + """

TASK — Condense this part of a longer document into a dense factual digest that another writer will use as their only source.
- Keep the section headings (as Markdown headings) and the order of ideas.
- Keep every key claim, finding, argument, definition, name, date, number and quantity exactly.
- Remove examples, repetition and rhetorical filler.
- Write compact bullet points. Target roughly one quarter of the original length.
- Never add information that is not in the text."""


RECONDENSE_SYSTEM = BASE_RULES + """

TASK — This is already a digest of a long document, but it is still too long. Condense it to roughly half its length
for another writer who will use it as their only source.
- Keep the section headings (as Markdown headings) and the order of ideas.
- Keep the central claims, conclusions and the most significant figures exactly.
- Merge repetitive items into aggregated statements (for example ranges, totals or the largest values), and drop
  minor figures that do not change the picture.
- Write compact bullet points. Never add information that is not in the text."""

def build_reduce_prompt(options: TransformOptions, digests: str, doc_context: str,
                        input_words: int | None = None) -> tuple[str, str]:
    system = "\n\n".join([BASE_RULES, _style_block(options, whole_document=True, input_words=input_words),
                          "SOURCE — You are given an ordered digest of a long document. Treat it as the complete source. "
                          "Cover the whole document, not just the beginning."])
    user = (f"<context>\n{doc_context}\n</context>\n\n" if doc_context else "") + \
        f"<text_to_transform>\n{digests}\n</text_to_transform>"
    return system, user


ANALYSIS_SYSTEM = """You analyse documents for a transformation pipeline. Respond with JSON only, no code fences.
Schema: {"topic": string, "summary": string (max 120 words), "document_type": string,
"key_terms": [string] (max 20, exact spelling from the text), "entities": [string] (max 20)}.
Use only information present in the input."""


def catalog() -> dict:
    """Public description of everything the UI can choose from."""
    return {
        "modes": [{"key": m.key, "label": m.label, "description": m.description, "strategy": m.strategy} for m in MODES.values()],
        "tones": [{"key": k, "label": TONE_LABELS[k], "description": v.split(": ", 1)[1]} for k, v in TONES.items()],
        "formats": [{"key": f.key, "label": f.label} for f in FORMATS.values()],
        "lengths": [{"key": "short", "label": "Short"}, {"key": "medium", "label": "Medium"}, {"key": "detailed", "label": "Detailed"}],
    }
