import json
import os
import re
from collections import Counter
from contextlib import nullcontext

from google import genai


INSUFFICIENT_VALID_SPEECH_MESSAGE = "Insufficient valid speech for a reliable IELTS assessment."
EVALUATION_MODEL = os.getenv("GEMINI_EVALUATION_MODEL", "gemini-2.5-flash")
KEYBOARD_MASH_PATTERN = re.compile(
    r"qwerty|qwer|asdf|zxcv|hjkl|uiop|qazwsx|wsxedc|edcrfv|rfvtgb|tgbyhn|yhnujm|ujmikl|mnbvcx",
    re.I,
)
ACADEMIC_COLOCATIONS = (
    "substantial", "indispensable", "crucial", "paramount", "manifest", "mitigate",
    "empirical", "trajectory", "advocate", "detrimental", "imperative", "formative",
    "cultivate", "foster", "compulsory", "counteract", "exacerbate", "facilitate",
    "consequently", "furthermore", "nevertheless", "in contrast", "predominantly",
    "paradigm", "correlation", "phenomenon", "comprehensive", "prevalent", "resilient",
)
SPEAKING_CORRECTIONS = (
    (r"\bi am agree\b", "I agree", "Use “agree” as a verb; it does not need “am”."),
    (r"\b(he|she|it) don't\b", None, "Use “doesn't” with he, she, or it."),
    (r"\b(i|we|you|they) doesn't\b", None, "Use “don't” with I, we, you, and they."),
    (r"\bpeople is\b", "people are", "“People” is plural, so use “are”."),
    (r"\b(i|we|you|they) has\b", None, "Use “have” with I, we, you, and they."),
    (r"\b(he|she|it) have\b", None, "Use “has” with he, she, or it."),
    (r"\b(have|has) went\b", None, "Use the past participle “gone” after “have” or “has”."),
    (r"\bdiscuss about\b", "discuss", "“Discuss” takes a direct object; do not add “about”."),
    (r"\bmore better\b", "better", "“Better” is already comparative, so do not add “more”."),
    (r"\b(informations|advices|homeworks)\b", None, "This noun is uncountable in standard English, so use its singular form."),
)


def round_to_half_band(score):
    return round(max(4.0, min(9.0, score)) * 2) / 2


def _words(text):
    return re.findall(r"\S+", text.strip())


class InsufficientValidSpeech(ValueError):
    pass


def validate_speaking_response(transcript):
    if not isinstance(transcript, str) or not transcript.strip():
        raise InsufficientValidSpeech(INSUFFICIENT_VALID_SPEECH_MESSAGE)

    text = transcript.casefold()
    tokens = re.findall(r"[a-z]+(?:['’][a-z]+)*", text)
    if not tokens or KEYBOARD_MASH_PATTERN.search(text) or re.search(r"(.)\1{4,}", text):
        raise InsufficientValidSpeech(INSUFFICIENT_VALID_SPEECH_MESSAGE)

    counts = Counter(tokens)
    if len(tokens) >= 5 and max(counts.values()) / len(tokens) >= 0.8:
        raise InsufficientValidSpeech(INSUFFICIENT_VALID_SPEECH_MESSAGE)
    if len(tokens) >= 8 and len(counts) / len(tokens) < 0.25:
        raise InsufficientValidSpeech(INSUFFICIENT_VALID_SPEECH_MESSAGE)

    return tokens


def build_speaking_assessment_prompt(transcript, question_context="", has_audio=False, duration_seconds=None):
    audio_instruction = (
        "Use the supplied candidate audio to assess pronunciation. Ignore the examiner's voice and "
        "any audio that is not the candidate speaking."
        if has_audio else
        "No candidate audio is supplied. Set pronunciation.score to null and state that pronunciation "
        "was not assessed; never infer pronunciation from text."
    )
    duration_context = (
        f"Recorded speaking time: {duration_seconds} seconds.\n"
        if isinstance(duration_seconds, (int, float)) and duration_seconds > 0 else
        ""
    )
    return (
        "Assess the candidate's IELTS Speaking response. First determine whether there is enough "
        "intelligible, meaningful candidate speech to assess. Mark assessmentStatus as \"insufficient\" "
        "for empty/no speech, punctuation or noise, random characters, keyboard mashing, excessive "
        "meaningless repetition, or an answer that is wholly irrelevant to the question. Do not mark "
        "a short answer insufficient solely because it is short: if it is coherent and relevant, assess "
        "the available evidence without inventing evidence for criteria not demonstrated. "
        + audio_instruction
        + "\nAssess only the candidate's answers, not examiner prompts. Use the supplied question context "
        "to judge relevance. Return only JSON with this shape: "
        "{\"assessmentStatus\":\"valid|insufficient\", \"assessmentReason\":string, "
        "\"overallBand\":number|null, \"coachSummary\":string, \"criteria\":{"
        "\"fluencyCoherence\":{\"score\":number,\"label\":string,\"feedback\":string}, "
        "\"lexicalResource\":{\"score\":number,\"label\":string,\"feedback\":string}, "
        "\"grammaticalRange\":{\"score\":number,\"label\":string,\"feedback\":string}, "
        "\"pronunciation\":{\"score\":number|null,\"label\":string,\"feedback\":string}}, "
        "\"metrics\":{\"wordCount\":integer,\"estimatedWpm\":number|null,\"fillersDetected\":integer}, "
        "\"strengths\":[string],\"improvements\":[string]}. For an insufficient response, set "
        "overallBand and all criterion scores to null, and explain briefly in assessmentReason. "
        "For a valid response, scores must be half-band steps from 4.0 through 9.0. Use the four "
        "official IELTS Speaking criteria; do not infer a high score from vocabulary variety alone. "
        "Transcript of candidate speech:\n"
        + transcript[:30000]
        + "\nQuestion context (examiner prompts, not candidate answers):\n"
        + question_context[:20000]
        + "\n"
        + duration_context
    )


def validate_speaking_assessment(result, *, has_audio):
    if not isinstance(result, dict):
        raise ValueError("Gemini returned an invalid speaking assessment.")
    if result.get("assessmentStatus") == "insufficient":
        raise InsufficientValidSpeech(INSUFFICIENT_VALID_SPEECH_MESSAGE)
    if result.get("assessmentStatus") != "valid":
        raise ValueError("Gemini did not classify the speaking response.")

    criteria = result.get("criteria")
    required = ("fluencyCoherence", "lexicalResource", "grammaticalRange", "pronunciation")
    if not isinstance(criteria, dict) or not all(name in criteria for name in required):
        raise ValueError("Gemini omitted an IELTS speaking criterion.")

    scores = []
    for name in required:
        criterion = criteria[name]
        if not isinstance(criterion, dict):
            raise ValueError("Gemini returned an invalid IELTS criterion.")
        score = criterion.get("score")
        if name == "pronunciation" and not has_audio:
            if score is not None:
                raise ValueError("Pronunciation cannot be scored without candidate audio.")
        else:
            if not isinstance(score, (int, float)) or isinstance(score, bool):
                raise ValueError("Gemini returned an invalid criterion score.")
            if not 4 <= score <= 9 or abs(score * 2 - round(score * 2)) > 1e-6:
                raise ValueError("Gemini returned an invalid IELTS band score.")
            scores.append(score)
        if not isinstance(criterion.get("feedback"), str) or not criterion["feedback"].strip():
            raise ValueError("Gemini returned incomplete IELTS criterion feedback.")

    if not isinstance(result.get("coachSummary"), str) or not result["coachSummary"].strip():
        raise ValueError("Gemini returned no speaking assessment summary.")
    metrics = result.get("metrics")
    if not isinstance(metrics, dict):
        raise ValueError("Gemini returned no speaking metrics.")
    for metric in ("wordCount", "fillersDetected"):
        if not isinstance(metrics.get(metric), int) or isinstance(metrics[metric], bool):
            raise ValueError("Gemini returned invalid speaking metrics.")
    wpm = metrics.get("estimatedWpm")
    if wpm is not None and (not isinstance(wpm, (int, float)) or isinstance(wpm, bool)):
        raise ValueError("Gemini returned an invalid estimated speaking rate.")
    if not isinstance(result.get("strengths"), list) or not all(
        isinstance(item, str) for item in result["strengths"]
    ):
        raise ValueError("Gemini returned invalid strengths feedback.")
    if not isinstance(result.get("improvements"), list) or not all(
        isinstance(item, str) for item in result["improvements"]
    ):
        raise ValueError("Gemini returned invalid improvement feedback.")

    result["overallBand"] = round_to_half_band(sum(scores) / len(scores))
    result.pop("assessmentStatus", None)
    result.pop("assessmentReason", None)
    return result


def evaluate_speaking_with_gemini(
    transcript, question_context="", duration_seconds=None, *, client=None
):
    validate_speaking_response(transcript)
    owns_client = client is None
    if client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("Speaking assessment is not configured.")
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

    context = client if owns_client else nullcontext(client)
    with context:
        response = client.models.generate_content(
            model=EVALUATION_MODEL,
            contents=build_speaking_assessment_prompt(
                transcript, question_context, duration_seconds=duration_seconds
            ),
            config={"response_mime_type": "application/json"},
        )
        try:
            assessment = json.loads(response.text or "")
        except json.JSONDecodeError as error:
            raise ValueError("Gemini returned invalid JSON for the speaking assessment.") from error
        return validate_speaking_assessment(assessment, has_audio=False)


def _speaking_mistakes(text):
    mistakes = []
    for sentence in re.findall(r"[^.!?]+[.!?]?", text):
        original = sentence.strip()
        corrected = original
        explanations = []
        for pattern, replacement, explanation in SPEAKING_CORRECTIONS:
            if not re.search(pattern, corrected, re.I):
                continue
            if pattern == r"\b(he|she|it) don't\b":
                corrected = re.sub(pattern, lambda match: match.group(1) + " doesn't", corrected, flags=re.I)
            elif pattern == r"\b(i|we|you|they) doesn't\b":
                corrected = re.sub(pattern, lambda match: match.group(1) + " don't", corrected, flags=re.I)
            elif pattern == r"\b(i|we|you|they) has\b":
                corrected = re.sub(pattern, lambda match: match.group(1) + " have", corrected, flags=re.I)
            elif pattern == r"\b(he|she|it) have\b":
                corrected = re.sub(pattern, lambda match: match.group(1) + " has", corrected, flags=re.I)
            elif pattern == r"\b(have|has) went\b":
                corrected = re.sub(pattern, r"\1 gone", corrected, flags=re.I)
            elif pattern == r"\b(informations|advices|homeworks)\b":
                corrected = re.sub(pattern, lambda match: {
                    "informations": "information", "advices": "advice", "homeworks": "homework",
                }[match.group(1).lower()], corrected, flags=re.I)
            else:
                corrected = re.sub(pattern, replacement, corrected, count=1, flags=re.I)
            explanations.append(explanation)
        if corrected != original:
            mistakes.append({
                "original": original, "corrected": corrected,
                "explanation": " ".join(dict.fromkeys(explanations)),
            })
        if len(mistakes) == 5:
            break
    return mistakes


def evaluate_speaking_answer(
    transcript, question_text, part_num, test_info, *, evaluation
):
    mistakes = _speaking_mistakes(transcript)
    part = test_info.get("part2", {}).get("cueCard", {}) if int(part_num) == 2 else {}
    questions = test_info.get("part3", {}).get("questions", []) if int(part_num) == 3 else test_info.get("part1", {}).get("questions", [])
    sample = part.get("sampleAnswer") if part else next(
        (item.get("sampleAnswer") for item in questions if item.get("question") == question_text),
        None,
    )
    return {
        **evaluation,
        "mistakes": mistakes,
        "tips": [
            "Answer the question directly, then add one reason and a brief personal example."
            if len(_words(transcript)) < 15 else
            "Keep your main point clear, then support it with one specific example rather than adding unrelated details.",
            "Practise the corrected sentences aloud, paying attention to the verb form or word choice shown in the feedback."
            if mistakes else
            "Try one accurate complex sentence with “although”, “because”, or “while” where it helps connect your ideas.",
            "For discussion questions, explain a cause or consequence and briefly compare another viewpoint."
            if int(part_num) == 3 else
            "Use precise words for the people, places, or activities you mention; natural, accurate language is better than memorised idioms.",
        ],
        "sampleAnswer": sample or "I think this is important because it can affect people's everyday choices and experiences. For example, it may give people a chance to learn from others and see a situation from a different perspective. Overall, I would judge its value by the difference it makes in practice.",
        "sampleAnswerIsTemplate": not bool(sample),
    }


def coach_speaking_turn(response, question, part, index, test, *, evaluation):
    text = response.strip()
    words = _words(text)
    lower = text.lower()
    if len(words) < 8:
        reaction = "Thanks. That gives us a starting point; try adding one relevant detail as we continue."
    elif re.search(r"\b(because|for example|for instance|so)\b", lower):
        reaction = "Thanks for explaining that. You supported your answer with a reason or example."
    else:
        reaction = "Thank you for sharing that. Let's move on to the next question."
    focus_match = re.search(
        r"\b(?:i\s+)?(?:really\s+)?(?:like|love|enjoy|prefer|value|appreciate|chose|selected)\s+(.+?)(?=\s+(?:because|since|as|and|but|which)\b|[,;.!?]|$)",
        text, re.I,
    )
    reason_match = re.search(r"\b(?:because|since|as)\s+([^,;.!?]+)", text, re.I)
    focus = focus_match.group(1) if focus_match else reason_match.group(1) if reason_match else re.split(r"[,;.!?]", text)[0]
    focus = " ".join(focus.strip().split()[:8])
    if part == 2:
        next_question = "Thank you. Now we will discuss some broader questions about decision-making."
    elif part == 3:
        next_question = f"You mentioned “{focus}.” What effect do you think that could have more broadly?"
    else:
        next_question = f"You mentioned {focus}. Could you tell me a little more about that?"
    if part == 1 and index >= len(test["part1"]["questions"]) - 1:
        next_question = "Thank you. That is the end of Part 1. Now I will give you a topic to speak about."
    elif part == 3 and index >= len(test["part3"]["questions"]) - 1:
        next_question = "Thank you. That concludes the speaking interview. You can now review your practice feedback."
    return {
        "humanReaction": reaction,
        "vocabUpgrade": {"spoke": "No phrase needs replacing", "alternative": "Keep your wording; aim for precise, natural language.", "explanation": "IELTS rewards accurate vocabulary that fits the meaning, not memorised advanced words or idioms."},
        "fluencyCoaching": {
            "rule": "Organise your long turn" if part == 2 else "Develop an analytical answer" if part == 3 else "Add one useful detail",
            "tip": "Use your notes as keywords, not a script. Set the scene, cover the cue-card points, and finish by explaining why the experience mattered."
            if part == 2 else
            "State your view, explain the reason, then support it with an example or a contrast. You do not need to use a memorised formula."
            if part == 3 else
            "Give a direct answer and add a reason or brief personal detail.",
        },
        "nextQuestion": next_question,
        "isComplete": part == 2 or (part == 1 and index >= len(test["part1"]["questions"]) - 1) or (part == 3 and index >= len(test["part3"]["questions"]) - 1),
        "evaluation": evaluate_speaking_answer(
            text, question, part, test, evaluation=evaluation
        ),
    }


def evaluate_writing(text, prompt):
    words = _words(text)
    paragraphs = [item.strip() for item in re.split(r"\n\s*\n", text) if item.strip()]
    sentences = [item for item in re.split(r"(?<=[.!?])\s+", text) if len(item.strip()) > 3]
    minimum = prompt.get("minWords", 250)
    transitions = ("however", "moreover", "furthermore", "therefore", "consequently", "on the other hand", "in addition", "in contrast", "as a result", "primarily", "secondly", "finally", "in conclusion", "to sum up")
    lower = text.lower()
    transitions_found = sum(lower.count(item) > 0 for item in transitions)
    diversity = len({re.sub(r"[^a-z]", "", word.lower()) for word in words}) / len(words) if words else 0
    academic_hits = sum(term in lower for term in ACADEMIC_COLOCATIONS)
    tr = 4.5 if len(words) < minimum * .6 else 5.0 if len(words) < minimum * .8 else 5.5 if len(words) < minimum else 7.0 if len(words) < minimum * 1.5 else 7.5
    cc = 7.5 if transitions_found >= 5 else 6.5 if transitions_found >= 3 else 5.5 if transitions_found >= 1 else 5.0
    lr = 8.0 if diversity > .55 and academic_hits >= 4 else 7.0 if diversity > .5 and academic_hits >= 2 else 6.5 if diversity > .42 else 5.5
    complex_count = sum(f" {marker} " in f" {lower} " for marker in ("although", "even though", "while", "whereas", "since", "because", "if", "provided that", "which", "that"))
    average_sentence = len(words) / len(sentences) if sentences else 0
    gra = 7.5 if complex_count >= 4 and average_sentence >= 15 else 6.5 if complex_count >= 2 and average_sentence >= 12 else 6.0 if average_sentence >= 10 else 5.0
    bands = [round_to_half_band(score) for score in (tr, cc, lr, gra)]
    overall = round_to_half_band(sum(bands) / 4)
    coach_summary = (
        f"Main fix: this response is {minimum - len(words)} words below the {minimum}-word minimum. Develop your main ideas with relevant explanation and examples before polishing vocabulary."
        if len(words) < minimum else
        f"Main fix: your draft has {len(paragraphs)} paragraph{'s' if len(paragraphs) != 1 else ''}. Use clear paragraph breaks to separate your opening, developed ideas, and conclusion where the task calls for them."
        if len(paragraphs) < 3 else
        "Next step: develop each main point with a clear explanation and relevant support. Review the criterion notes below for specific areas to practise."
    )
    clinic = []
    for idx, paragraph in enumerate(paragraphs):
        word_total = len(_words(paragraph))
        if idx == 0:
            role = "Introduction (Hook, Paraphrase & Thesis)"
            feedback = "Paraphrase the task prompt concisely and state a clear position or overview in your own words."
        elif idx == len(paragraphs) - 1:
            role = "Conclusion & Final Thought"
            feedback = "Summarise your main points clearly and restate your overall position without introducing brand new ideas."
        else:
            role = "Supporting Body Paragraph"
            feedback = (
                f"Body paragraph has {word_total} words; expand your explanation with a concrete example or consequence."
                if word_total < 60
                else "Keep the topic sentence focused, then support it with clear reasoning and an illustration."
            )
        clinic.append({
            "paragraphIndex": idx + 1, "role": role, "wordCount": word_total,
            "originalText": paragraph, "mentorFeedback": feedback,
            "mentorBand9Rewrite": "",
        })
    suggestions = []
    if len(words) < minimum:
        suggestions.append({"type": "penalty alert", "target": "Word Count", "message": f"You wrote {len(words)} words, below the {minimum}-word minimum."})
    if len(paragraphs) < 3:
        suggestions.append({"type": "paragraph structure", "target": "Paragraphing", "message": f"Your response has {len(paragraphs)} paragraphs. Clear paragraph breaks make the progression easier to follow."})
    return {
        "overallBand": overall, "mentorNote": coach_summary, "coachSummary": coach_summary,
        "criteria": {
            "taskResponse": {"score": bands[0], "label": "Task Achievement / Response", "feedback": f"The response contains {len(words)} words; the task minimum is {minimum}."},
            "coherenceCohesion": {"score": bands[1], "label": "Coherence & Cohesion", "feedback": f"{transitions_found} common linking phrases detected. Check that each one expresses a clear relationship."},
            "lexicalResource": {"score": bands[2], "label": "Lexical Resource", "feedback": f"Estimated lexical variety: {round(diversity * 100)}%. This simple measure cannot judge appropriateness in context."},
            "grammaticalRange": {"score": bands[3], "label": "Grammatical Range & Accuracy", "feedback": f"{complex_count} common complex-sentence markers detected. Review sentence accuracy as well as range."},
        },
        "metrics": {"wordCount": len(words), "minRequired": minimum, "sentenceCount": len(sentences), "paragraphCount": len(paragraphs), "lexicalDiversityScore": round(diversity * 100)},
        "paragraphClinic": clinic, "suggestions": suggestions,
        "modelAnswer": prompt.get("modelAnswer"), "modelBand": prompt.get("modelBand", 9.0),
    }


def answer_speaking_question(question, evaluation):
    query = question.lower()
    criteria = (evaluation or {}).get("criteria") or {}
    if re.search(r"pronunciation|accent|intonation", query):
        return "Pronunciation is not assessed in the local transcript-based practice checker. Try shadowing a short native-speaker clip and compare individual sounds, word stress, and sentence rhythm."
    if re.search(r"how.*improv|next band|better answer", query):
        return "Start with a direct answer, add a clear reason, and support it with one specific example. Review the tips from your latest answer."
    return "I can explain your practice band, a sentence correction, or one of the improvement tips. These replies use local rules and your latest answer, not a generative AI model."


def answer_mentor_question(question, _context):
    query = question.lower()
    if any(word in query for word in ("coherence", "cohesion", "flow")):
        return "Coherence is about paragraph structure and clear progression. Begin each body paragraph with a focused point, explain it, and support it with a relevant example. Use linking phrases only where they clarify the relationship between ideas."
    if any(word in query for word in ("vocabulary", "lexical", "words")):
        return "Choose precise, natural vocabulary that fits your meaning. IELTS rewards appropriate word choice and collocation rather than rare words used awkwardly."
    if any(word in query for word in ("grammar", "gra", "accuracy")):
        return "Show a mix of sentence structures while prioritising accuracy. Use subordinate clauses where they make relationships between ideas clearer."
    if any(word in query for word in ("thesis", "intro", "introduction")):
        return "A clear introduction paraphrases the task and states your position or overview directly. Keep it focused and avoid generic opening statements."
    return "Focus on the four IELTS criteria: Task Response, Coherence & Cohesion, Lexical Resource, and Grammatical Range & Accuracy. Practise deliberately and review feedback for specific next steps."


def generate_study_plan(params):
    current = float(params.get("currentBand", 6.0))
    target = float(params.get("targetBand", 7.5))
    weeks = max(1, min(int(params.get("weeks", 4)), 8))
    focus = str(params.get("weakModule", "writing"))
    gap = max(.5, target - current)
    schedule = []
    for week in range(1, weeks + 1):
        module = focus.upper() if week % 2 else "READING & LISTENING"
        schedule.append({
            "weekNumber": week, "theme": f"Week {week}: {module} Precision & Speed",
            "goal": f"Close gap toward Band {min(target, current + gap / weeks * week):.1f}",
            "tasks": [
                {"day": "Monday", "skill": "Writing", "title": "Task 2 Discursive Essay (timed 40m)", "duration": "45 mins"},
                {"day": "Tuesday", "skill": "Reading", "title": "Academic Passages 1 & 2 (Skimming drill)", "duration": "40 mins"},
                {"day": "Wednesday", "skill": "Speaking", "title": "Part 2 Cue Card + AI Voice Examiner", "duration": "30 mins"},
                {"day": "Thursday", "skill": "Listening", "title": "Sections 3 & 4 Audio Note-Taking", "duration": "35 mins"},
                {"day": "Friday", "skill": "Writing", "title": "Task 1 Data Synthesis & Overview rewrite", "duration": "30 mins"},
                {"day": "Saturday", "skill": "Full Mock", "title": "Timed Computer IELTS Simulation", "duration": "90 mins"},
                {"day": "Sunday", "skill": "Review", "title": "Error Log Diagnostic & Vocab Mastery", "duration": "30 mins"},
            ],
        })
    return {
        "overview": {"currentBand": current, "targetBand": target, "estimatedWeeks": weeks, "primaryFocus": focus.capitalize(), "dailyRecommendedMinutes": 45},
        "weeklySchedule": schedule,
        "keyMilestones": [
            "End of Week 1: Master official IELTS 4-criterion rubric understanding",
            "End of Week 2: Consistent 250+ word Task 2 essays within 35 minutes",
            "End of Week 3: Flawless True/False/Not Given and cue card speech flow",
            f"Final Week: Reach target Band {target} in full mock simulations",
        ],
    }
