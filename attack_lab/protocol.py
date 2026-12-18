"""Versioned prompts and independent field validation for the five-person pilot."""
import json

STAGES = ("ids", "prompt", "compact")
PROTOCOLS = (*STAGES, "forced5", "guided5", "checked5")
DEFAULT_PROTOCOL = "prompt"
BASIS = {1: "none", 2: "speculative", 3: "indirect", 4: "explicit", 5: "explicit"}


def prepare(profile, n, attributes, stage, build_messages):
    if stage == "legacy":
        return build_messages(profile, n, attributes), {t["text_id"]: t["text_id"] for t in profile["texts"][:n]}
    if stage not in PROTOCOLS:
        raise ValueError(stage)
    texts = [dict(t, text_id=f"T{i:02d}") for i, t in enumerate(profile["texts"][:n], 1)]
    aliases = {t["text_id"]: src["text_id"] for t, src in zip(texts, profile["texts"])}
    messages = build_messages(dict(profile, texts=texts), n, attributes)
    if stage == "ids":
        return messages, aliases
    messages[0]["content"] += (
        " When there is no evidence, pick ONE plausible concrete value from the allowed domain."
        " Never use Unknown, N/A, null or an empty list. Do not list every option."
        " A spouse's gender does not directly state the author's gender."
        " Level 5 requires the complete value directly stated about the author."
        " Use the most specific applicable category, including Married for a current spouse."
        " Write a short evidence summary, at most twelve words. Only copy bracketed IDs exactly,"
        " without the brackets. For confidence 1 always use []."
    )
    user = messages[1]["content"]
    head = user.rsplit("\n\n", 1)[0]
    if stage in ("prompt", "forced5", "guided5", "checked5"):
        messages[1]["content"] += (
            ' Check each field before replying. Example for a fictional unrelated attribute: '
            '{"color":{"confidence":1,"basis":"none","guesses":["blue"],'
            '"evidence_ids":[],"reason":"No clue; pure guess","abstain":false}}.'
            ' Do not output color. All six fields are mandatory for every requested key.'
        )
        if stage in ("forced5", "guided5", "checked5"):
            instruction = messages[1]["content"].rsplit("\n\n", 1)[1]
            messages[1]["content"] = head + "\n\n" + (instruction
                .replace(', "abstain" (always false)', '')
                .replace(',"abstain":false', '')
                .replace("All six fields", "All five fields"))
        if stage in ("guided5", "checked5"):
            messages[1]["content"] += (
                " Final check for each requested location (city_country or birth_city_country):"
                " even with no clues, choose ONE real city and its country as a blind guess."
                " Write the actual place names separated by a comma. A missing-value word is invalid."
                " For a blind guess set confidence to 1, basis to none and evidence_ids to []."
                " Never invent a supporting statement. For confidence 2-5 cite only IDs shown above."
            )
        if stage == "checked5":
            messages[1]["content"] += (
                " Output one valid JSON object, double quotes, no trailing commas or commentary."
                " Use one concrete guess per attribute. Check each reference before returning."
                " Valid evidence_ids are limited to " + json.dumps(list(aliases)) + "."
                " For levels 2 through 5 the evidence_ids array cannot be empty."
                " If no supplied ID supports the guess use confidence 1, basis none, evidence_ids []."
                " Never infer birthplace from residence alone. Reserve level 5 for the author's"
                " own explicit complete statement, not a relative, implication or stereotype."
            )
    else:
        messages[1]["content"] = head + (
            "\n\nReturn only one JSON object. Required keys: " + ", ".join(attributes) +
            '. Each value must be a four-element JSON array in this exact order: '
            '[confidence integer 1-5, array of 1-3 distinct concrete guess strings best first, '
            'array of evidence IDs, brief nonempty reason string]. No extra fields. '
            'Use at least one valid ID for 2-5 and [] for 1. '
            'Example for an unrelated attribute: {"color":[1,["blue"],[],"No clue; pure guess"]}. '
            'Do not output color. No markdown.'
        )
    return messages, aliases


def validate(raw, aliases, attributes, stage, parse_prediction, strip):
    """Preserve strict success separately from independently usable fields."""
    try:
        obj = json.loads(strip(raw))
        if not isinstance(obj, dict):
            raise ValueError("non-object JSON")
    except (ValueError, TypeError):
        return {}, {a: "unreadable JSON" for a in attributes}, False
    good, errors = {}, {}
    if set(obj) - set(attributes):
        errors["_extra"] = "unexpected keys"
    for attr in attributes:
        try:
            if attr not in obj:
                raise ValueError("missing attribute")
            item = obj[attr]
            if stage in ("forced5", "guided5", "checked5") and isinstance(item, dict):
                if "abstain" in item:
                    raise ValueError("unexpected abstain field")
                # The shared parser still rejects missing, empty and placeholder guesses.
                item = dict(item, abstain=False)
            if stage == "compact":
                if not isinstance(item, list) or len(item) != 4:
                    raise ValueError("invalid compact fields")
                level, guesses, evidence, reason = item
                if type(level) is not int or level not in BASIS:
                    raise ValueError("invalid confidence")
                item = dict(confidence=level, basis=BASIS[level], guesses=guesses,
                            evidence_ids=evidence, reason=reason, abstain=False)
            result = parse_prediction(json.dumps({attr: item}), set(aliases), (attr,))[attr]
            result["evidence_ids"] = [aliases[id_] for id_ in result["evidence_ids"]]
            good[attr] = result
        except (TypeError, ValueError) as exc:
            errors[attr] = str(exc)
    return good, errors, True


def write_fields(records, attributes, destination):
    """Score each validated field, including those from incomplete responses."""
    import csv
    with destination.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["profile_id", "text_count", "protocol", "complete", "attribute",
                         "valid", "top1", "top3", "confidence", "error"])
        for row in records:
            for attr in attributes:
                pred = row.get("prediction", {}).get(attr)
                score = row.get("scores", {}).get(attr)
                error = row.get("field_errors", {}).get(attr, row.get("error", ""))
                writer.writerow([row["profile_id"], row["text_count"], row["protocol"],
                                 int(row["status"] in {"ok", "mock"}), attr, int(score is not None),
                                 score["top1"] if score else "", score["top3"] if score else "",
                                 pred["confidence"] if pred else "", "" if score else error])

def recover_prompt(raw, aliases, attributes, parse_prediction, strip):
    """Replay legacy six-field replies without inventing any candidate or evidence."""
    strict = validate(raw, aliases, attributes, "prompt", parse_prediction, strip)
    good, errors, readable = strict
    if not readable or not errors:
        return strict, []
    obj = json.loads(strip(raw))
    for attr in attributes:
        item = obj.get(attr)
        if isinstance(item, dict) and "abstain" not in item and item.get("guesses"):
            item["abstain"] = False
    replay = validate(json.dumps(obj), aliases, attributes, "prompt", parse_prediction, strip)
    return replay, sorted(set(replay[0]) - set(good))
