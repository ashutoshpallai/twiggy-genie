"""Small, deterministic language helpers. Never interpret model output as consent."""
import re

# Roman-script Hinglish; intentionally limited to tested food-ordering phrases.
HINDI_SIGNAL = re.compile(r"\b(?:mujhe|muje|chahiye|dikhao|dikha|sabhi|saare|sare|bina|aur|rupaye|rupay|rupees|teekha|tikha|mirchi|moongfali|mungfali|karo|karna|kar\s+do|nahi|nahin|mat|wala|andar|mein|se\s+kam|ek|teen|char|paanch)\b", re.I)

def normalize_message(text):
    t = text.casefold().replace("’", "'").strip()
    if re.fullmatch(r"(?:haan|han|ha|ji haan)(?:\s+(?:order\s+)?kar\s+do)?[.! ]*", t):
        return "yes"
    if re.fullmatch(r"(?:nahi|nahin|na|nahi chahiye|mat karo|order mat karo|order mat karna|no thanks)[.! ]*", t):
        return "no"
    # Preserve negation: a refusal is not authorization or a food request.
    if re.search(r"\b(?:order|add)\s+mat\s+(?:karo|karna|kar|kar\s+do)\b|\bmat\s+(?:order|add)\b|\b(?:do not|don't|never)\s+(?:order|add|place)\b", t):
        return "no"
    # A food refusal (as distinct from a recognized allergen exclusion) must not turn into an order.
    if re.search(r"\b(?:nahi|nahin) chahiye\b",t) and not re.search(
        r"\b(?:peanuts?|moongfali|mungfali|milk|doodh|eggs?|anda|gluten|soy|shellfish|nuts?)\s+(?:nahi|nahin) chahiye\b",t
    ):
        return "no"
    if not HINDI_SIGNAL.search(t):
        return t
    if re.fullmatch(r"(?:aur|more)\s+(?:dishes?\s+)?(?:dikhao|dikha do)[.! ]*", t):
        return "show more"
    if re.fullmatch(r"(?:cart|my cart)\s+(?:dikhao|dikha do)[.! ]*", t):
        return "show cart"
    rules = [
        (r"\b(?:pichla|pichhla|last)\s+order\s+(?:phir\s+se|repeat)(?:\s+kar\s+do)?\b", "repeat last order"),
        (r"\b(?:mera|meri)\s+(?:usual|pasandida|favourite|favorite)\b", "my usual"),
        (r"\b(?:kitna\s+hua|cart\s+ka\s+total)\b", "view cart"),
        (r"\b(?:order\s+kahan\s+hai|mera\s+order\s+kaha\s+hai)\b", "track order"),
        (r"\b(\d+)\s*(?:minutes?|mins?|minute|min)\s*(?:mein|me|ke andar|andar)\b", r"in \1 minutes"),
        (r"\b(\d[\d,]*)\s*(?:rupaye|rupay|rupees|rs\.?|₹)?\s*(?:ke andar|se kam|tak)\b", r"under \1"),
        (r"\b(?:moongfali|mungfali|moongphali)\b", "peanut"),
        (r"\b(?:doodh)\b", "milk"),
        (r"\b(?:anda|ande)\b", "egg"),
        (r"\b(?:peanuts?|milk|eggs?|gluten|soy|shellfish|nuts?)\s+(?:nahi|nahin|mat)\s+(?:chahiye|dalo|daalna)?\b", lambda m: "without "+m.group().split()[0]),
        (r"\b(?:kam\s+(?:teekha|tikha|mirchi)|zyada\s+teekha\s+nahi)\b", "less spicy"),
        (r"\b(?:teekha|tikha|masaledar)\b", "spicy"),
        (r"\b(?:sabhi|saare|sare|sab)\b", "all"),
        (r"\b(?:dikhao|dikha do|dikha)\b", "show"),
        (r"\b(?:bina)\b", "without"),
        (r"\b(?:aur)\b", "and"),
        (r"\b(?:kar do|kardo|karo|karna)\b", ""),
        (r"\b(?:ek)\b", "one"),
        (r"\b(?:do)\b(?=\s+[a-z])", "two"),
        (r"\b(?:teen)\b", "three"),
        (r"\b(?:char|chaar)\b", "four"),
        (r"\b(?:paanch|panch)\b", "five"),
        (r"\b(?:mujhe|muje|chahiye|wala|wali|wale|please|bhai|yaar)\b", ""),
    ]
    requested = bool(re.search(r"\b(?:chahiye|mujhe|muje)\b", t))
    for pattern, replacement in rules:
        t = re.sub(pattern, replacement, t)
    t = re.sub(r"\s+", " ", t).strip()
    if requested and not re.search(r"\b(?:show|list|order|add|get|want|recommend|usual|repeat)\b", t):
        t = "order " + t
    return t

MEMORY_REQUEST = re.compile(r"^(?:show\s+)?(?:my usual|usual(?: order)?|my favou?rite(?: dish)?|recommend (?:based on )?(?:my )?(?:past|previous) orders|repeat (?:my )?last order|order again|reorder (?:my )?last order|same as last time)(?:[.! ]*)$", re.I)
LAST_ORDER_REQUEST = re.compile(r"repeat|order again|reorder|same as last time",re.I)

# Standalone filters are continuations only in a prior search context.
REFINEMENT = re.compile(r"^(?:(?:only|please|make it)\s+)?(?:under|within|below|at most|less than|up to|budget|in\s+\d|no\b|without\b|avoid\b|less spicy|not spicy|mild\b|spicy\b|vegetarian\b|veg\b|jain\b)",re.I)
