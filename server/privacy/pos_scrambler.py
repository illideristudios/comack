"""
Stochastic Part-of-Speech (POS) Scrambler for "Differential Privacy".
Swaps a fraction of words for random words of the exact same part of speech
(Penn Treebank tag from nltk's perceptron tagger), so the sentence stays grammatical:
nouns for nouns (plural for plural), proper nouns for proper nouns, verbs in the same
tense, adjectives, -ly adverbs, and prepositions for prepositions.
Replacements come from the Brown corpus (1M tagged words of real English), so there are
thousands of candidates per part of speech, already correctly inflected.
"""
import functools
import hashlib
import json
import logging
import os
import random
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("comack.scrambler")

# nltk takes about a second to import, so it is only imported when first needed.

CACHE_FORMAT = 1  # bump when the way pools are built changes

# Brown corpus tag -> Penn tag (the tagger's tagset). NPS (plural proper nouns) is left out:
# it is tiny and mostly nationalities, including a slur.
BROWN_TO_PENN = {
    "NN": "NN", "NNS": "NNS", "NP": "NNP", "VB": "VB", "VBD": "VBD", "VBG": "VBG",
    "VBN": "VBN", "VBZ": "VBZ", "JJ": "JJ", "RB": "RB"
}

# Words from the (1961) Brown corpus never used as replacements: dropped in at random, each
# could turn an innocent sentence into a racial or bigoted jab. Swearing is fine.
BLOCKLIST = {
    # slurs and insults
    "negro", "negroes", "nigger", "niggers", "savage", "savages", "bastard", "bastards",
    "retarded", "retard", "retardation", "queer", "bitch", "gypsy", "gypsies", "crackers",
    "japs", "injun", "injuns", "coons", "whore", "whores", "hun", "dyke", "kraut", "krauts",
    "paddies", "mick", "cripple", "spic", "squaw", "wop", "wops", "pansy", "pansies", "gay",
    "homosexuals", "hillbilly", "rape",
    # everyday words that double as racial slurs or stereotypes
    "colored", "swarthy", "aborigine", "aborigines", "jig", "spade", "spades", "gyp", "eskimo",
    "shylock", "ape", "monkey", "buck", "bucks", "breed", "ebony", "jungle", "jungles", "sheik",
    "ching", "orient", "turk",
    # skin colour and race
    "blackman", "whitey", "whiteman", "black", "blackness", "white", "whites", "brown",
    "yellow", "red", "dark", "nonwhite", "race", "races", "racial", "redcoat", "redcoats",
    # hate groups, Nazis, slavery, segregation
    "klan", "klux", "nazi", "hitler", "adolf", "eichmann", "heydrich", "globocnik", "reich",
    "majdanek", "holocaust", "fascism", "lalaurie", "calhoun", "slave", "slaves", "slavery",
    "plantation", "freedmen", "confederacy", "dixieland", "segregation", "segregated",
    "segregationist", "desegregation", "desegregated", "supremacy", "ghetto", "ghettos", "urban"
}

# Only prepositions that rarely act as conjunctions ("for", "after", "since" often do), so a
# swap never turns "after he left" into "beneath he left". Used both to pick and to replace.
PREPOSITIONS = {
    "above", "across", "against", "along", "amid", "among", "around", "at", "behind",
    "below", "beneath", "beside", "beyond", "by", "from", "in", "inside", "into", "near",
    "of", "off", "on", "onto", "outside", "over", "through", "throughout", "toward",
    "towards", "under", "underneath", "upon", "with", "within", "without"
}

# be / have / do / get forms and modals carry grammar, not content. Never swapped, whatever
# the tagger says (it tags a sentence-initial "Can" as a proper noun).
AUXILIARIES = {
    "be", "am", "is", "are", "was", "were", "been", "being", "have", "has", "had",
    "having", "do", "does", "did", "doing", "done", "get", "gets", "got", "gotten", "getting",
    "can", "could", "will", "would", "shall", "should", "may", "might", "must"
}


def _ensure(resource: str, package: str):
    """Make sure an nltk resource is installed: a one-time download into ~/nltk_data."""
    import nltk
    try:
        nltk.data.find(resource)
        return
    except LookupError:
        pass
    try:
        reason = None if nltk.download(package, quiet=True) else "the download failed"
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"  # never empty, unlike str(e)
    if reason:
        message = (f"The privacy scrambler needs the nltk resource '{resource}', which is not installed "
                   f"and could not be downloaded ({reason}). With a network connection run "
                   f"`python -m nltk.downloader {package}`, or point NLTK_DATA at a folder that has it.")
        logger.error(message)
        raise RuntimeError(message)


def _build_pools() -> Dict[str, List[str]]:
    """Every Brown corpus word used 3+ times, grouped by Penn tag. Reads the whole corpus."""
    _ensure("corpora/brown", "brown")
    from nltk.corpus import brown
    counts = Counter()
    for word, tag in brown.tagged_words():
        penn = BROWN_TO_PENN.get(tag.split("-")[0])
        if penn and word.isalpha() and len(word) > 2:
            counts[(penn, word)] += 1
    out: Dict[str, List[str]] = {}
    for (penn, word), n in counts.items():
        w = word.lower()
        if n < 3 or w in BLOCKLIST or w in AUXILIARIES:
            continue
        if not (word.istitle() if penn == "NNP" else word.islower()):
            continue
        if penn == "RB" and not w.endswith("ly"):
            continue
        out.setdefault(penn, []).append(word)
    return out


def _cache_path() -> Path:
    """Where the built pools are kept. The name carries a hash of everything that decides
    their contents, so editing the blocklist or the tag mapping starts a new file."""
    from server import config
    rules = [CACHE_FORMAT, sorted(BLOCKLIST), sorted(AUXILIARIES), sorted(BROWN_TO_PENN.items())]
    key = hashlib.sha256(json.dumps(rules).encode()).hexdigest()[:16]
    return Path(config.DATA_DIR) / "cache" / f"scrambler_pools_{key}.json"


def _read_cache(path: Path) -> Optional[Dict[str, List[str]]]:
    """The cached pools, or None if the file is missing or is not a pools file."""
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cached, dict) or not cached:
        return None
    if not all(isinstance(words, list) and all(isinstance(w, str) for w in words)
               for words in cached.values()):
        return None
    return cached


def _write_cache(path: Path, built: Dict[str, List[str]]) -> None:
    """Best effort: a server that cannot write its cache just rebuilds the pools next start."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        (path.parent / ".gitignore").write_text("*\n", encoding="utf-8")
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(built), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        logger.warning(f"Could not cache the scrambler word pools at {path}: {e}")


_pools_lock = threading.Lock()


@functools.cache
def _pools_once() -> Dict[str, List[str]]:
    path = _cache_path()
    cached = _read_cache(path)
    if cached is not None:
        return cached
    built = _build_pools()
    _write_cache(path, built)
    return built


def pools() -> Dict[str, List[str]]:
    """Every Brown corpus word used 3+ times, grouped by Penn tag (~19k words). The first
    build reads the corpus (~2s, plus importing nltk); it is cached as JSON under the data
    directory, so later server starts load it in a few milliseconds without nltk.
    Built once however many threads ask first: the others wait for that build."""
    with _pools_lock:
        return _pools_once()


pools.cache_clear = _pools_once.cache_clear  # forget the in-memory pools (tests)


def _tag(words: List[str]) -> List[Tuple[str, str]]:
    _ensure("taggers/averaged_perceptron_tagger_eng", "averaged_perceptron_tagger_eng")
    import nltk
    return nltk.pos_tag(words)


def _replacement(word: str, tag: str, rng=random) -> Optional[str]:
    """A random word with the same part of speech, or None if this word must not be swapped."""
    w = word.lower()
    if "'" in w or w in AUXILIARIES:
        return None
    if tag == "IN":
        return rng.choice(sorted(PREPOSITIONS - {w})) if w in PREPOSITIONS else None
    if tag == "RB" and not w.endswith("ly"):
        return None
    pool = pools().get("VB" if tag == "VBP" else tag)
    return rng.choice(pool) if pool else None


def _swap_digits(match: re.Match, rng=random) -> str:
    num = match.group()
    if sum(c.isdigit() for c in num) < 3:
        return num
    return "".join(rng.choice("0123456789".replace(c, "")) if c.isdigit() else c for c in num)


def scramble_digits(text: str, rng: Optional[random.Random] = None) -> str:
    """Every digit of every 3+ digit number (phone, house, card numbers) becomes a different
    random digit. Separators join groups, so 555-1234 and 1,234 count as one number.
    Pass `rng` for repeatable output; by default the module-level random is used."""
    rng = random if rng is None else rng
    return re.sub(r"\d(?:[\d,.\-]*\d)?", lambda match: _swap_digits(match, rng), text)


def scramble_text(text: str, scramble_rate: float = 0.10, rng: Optional[random.Random] = None) -> str:
    """
    Replaces every digit of 3+ digit numbers, then about scramble_rate of all words with
    random words of the same part of speech. Preserves capitalization, punctuation, and spacing.
    Pass `rng` for repeatable output; by default the module-level random is used.
    """
    if not text or not text.strip():
        return text
    rng = random if rng is None else rng
    text = scramble_digits(text, rng)

    tokens = re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)*|[^A-Za-z\s]+|\s+", text)
    word_idx = [i for i, t in enumerate(tokens) if t[0].isalpha()]
    tags = _tag([tokens[i] for i in word_idx])

    swaps = {}
    for i, (word, tag) in zip(word_idx, tags):
        sub = _replacement(word, tag, rng)
        if sub and sub.lower() != word.lower():
            swaps[i] = sub

    # Stochastic rounding: exactly scramble_rate of all words on average, even for short sentences.
    k = min(len(swaps), int(scramble_rate * len(word_idx) + rng.random()))
    for i in rng.sample(sorted(swaps), k):
        sub, orig = swaps[i], tokens[i]
        if orig.isupper() and len(orig) > 1:
            sub = sub.upper()
        elif orig[0].isupper():
            sub = sub[0].upper() + sub[1:]
        tokens[i] = sub
    return "".join(tokens)
