"""The synthetic corpus of the 1.1.0 replay lock.

Every sentence here was invented for this file.  The corpus is run once under
the published gtrex 1.1.0 wheel (``make_golden.py``), and the outcomes are
stored in ``tests/fixtures/replay_1_1_0.json``.  ``tests/test_replay_1_1_0.py``
then runs the same corpus under the tree being tested and compares.

This module imports only the public gtrex API, so it runs unchanged under
1.1.0 and under later releases.  Changing a source or a claim changes
:func:`corpus_digest`, and the test then asks for a fixture regenerated from
the 1.1.0 wheel: the expected values are never taken from the candidate.

Non-ASCII characters are written as escapes.  Only characters whose Unicode
properties have been the same since Unicode 13 are used, so one fixture holds
on Python 3.10 to 3.14.

Besides the cases, the module lists the characters and words of the *rule
sweeps* (``SWEEP_CHARACTERS``, ``SWEEP_WORDS`` and the two lists after them).
A sweep puts one character or one word into a fixed sentence and records what
1.1.0 does with it, so a rule table that gains, loses or moves one entry
changes a record.

Case families (the letter is the first character of every case id):

a  one claim per tier: exact, whitespace, typography, case, skeleton only
b  every verdict, including degenerate claims and a lone vulgar fraction
c  ellipsis: fragment lengths, the source's own dots, an inner ellipsis
d  lexical boundaries around figures, compounds, joined words and marks
e  a sentence repeated three times; the offset-bound checks use it
f  declared layout markers (a heading tag and a cell separator)
g  the skeleton figure collision, in both directions
h  repair: near misses, planted edits, one refusal per guard, the reach of
   each guard rule, salvage
p  the drift probes with their control
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from typing import Any

from gtrex import DEFAULT, PERMISSIVE, STRICT, Policy

#: An invented heading tag (``@@H1@@`` to ``@@H9@@``) and a cell separator.
MARKER_PATTERN = r"@@H[0-9]@@|\|"

NBSP = "\u00a0"
NNBSP = "\u202f"
ZWSP = "\u200b"
SHY = "\u00ad"
NB_HYPHEN = "\u2011"
EN_DASH = "\u2013"
EM_DASH = "\u2014"
LSQ, RSQ, LDQ, RDQ = "\u2018", "\u2019", "\u201c", "\u201d"
ELLIPSIS = "\u2026"
HALF = "\u00bd"
SUPER_ONE = "\u00b9"
FI, FFI = "\ufb01", "\ufb03"
E_ACUTE = "\u00e9"
COMBINING_ACUTE = "\u0301"
MINUS = "\u2212"
FRACTION_SLASH = "\u2044"
LOW_SQ, REVERSED_SQ, LOW_DQ, REVERSED_DQ = "\u201a", "\u201b", "\u201e", "\u201f"
HORIZONTAL_BAR = "\u2015"
HYPHEN, FIGURE_DASH = "\u2010", "\u2012"
ZWNJ, ZWJ, BOM = "\u200c", "\u200d", "\ufeff"
FIGURE_SPACE, THIN_SPACE = "\u2007", "\u2009"
SUB_TWO = "\u2082"
SHARP_S = "\u00df"
WORD_JOINER = "\u2060"
GRAPHEME_JOINER = "\u034f"
#: A character outside the Basic Multilingual Plane (assigned in Unicode 6.0):
#: one code point, two UTF-16 code units, four UTF-8 bytes.
ANGLER = "\U0001f3a3"

BELL = "The bell is rung twice at the turn of the tide."
ARBOR = "the arbor team replaced the blue latch beside the south gate"
RED_LAMP = "The red lamp hangs over the net loft."

SOURCES: dict[str, str] = {
    "plain": (
        "The harbour ledger lists nine moorings on the east quay. "
        "Each mooring is inspected by the night warden before the spring tide. "
        "The warden records the depth of the water and the state of every rope. "
        "A cracked bollard was replaced with a cast iron post in the second week. "
        "Visitors may tie up for two nights without paying the berth fee. "
        "The ferry does not run when the fog horn has sounded three times."
    ),
    "wrapped": (
        "Nursery notes for the lower terrace.\n\n"
        "    The pear trees along the north wall were pruned in the\n"
        "    first week, and the cuttings were stacked beside the\n"
        "    compost bays.\n\n"
        "The water butt holds" + NBSP + "240" + NBSP + "litres when it is full.\n"
        "A narrow gap of" + NNBSP + "15" + NNBSP + "cm is left between the cold frames.\n"
        "\tThe beehives face the morning sun\tand are sheltered\r\n"
        "\tfrom the west wind by a hazel hedge.\n"
    ),
    "typography": (
        "The potter" + RSQ + "s wheel turns at 60" + EN_DASH + "120 revolutions a minute. "
        "She said, " + LDQ + "the glaze must rest overnight before the second firing."
        + RDQ + " "
        "The slip is a well" + NB_HYPHEN + "mixed blend of clay &amp; water. "
        "Each kiln" + ZWSP + "shelf carries twelve bowls, and the tem" + SHY + "per" + SHY
        + "a" + SHY + "ture is checked every hour. "
        "The studio opens at nine&nbsp;o" + RSQ + "clock " + EM_DASH + " never earlier. "
        "Mix " + HALF + " cup of ash into the glaze. "
        "The " + FI + "ring log is kept in the o" + FFI + "ce."
    ),
    "ellipsis": (
        "The lighthouse keeper wrote: the lamp was trimmed at dusk... and again at "
        "midnight. "
        "The lens is turned by a brass clockwork that must be wound every four hours "
        "through the night. "
        "Spare wicks are stored in the dry cupboard under the stairs beside the oil "
        "cans and the signal flags. "
        "The relief keeper rows out from the village pier at first light, weather "
        "permitting, and carries fresh bread and lamp oil for the week ahead. "
        "The log book is signed by the keeper at the end of each watch before the "
        "relief arrives."
    ),
    "figures": (
        "Revenue was 12.5 thousand crowns in the first quarter. "
        "The deposit of $1,000.50 was returned in full. "
        "The pier was closed for repairs.3 It reopened in 2021" + SUPER_ONE
        + " after the storm season. "
        "Steps: 1. coil the rope 2. check the lamp 3. log the depth. "
        "The council granted a non-exclusive licence for the slipway. "
        "Late mooring feesAny vessel that stays past noon pays double. "
        "The account showed a balance of -$40 at the close. "
        "The tide gauge fell by -5 cm overnight. "
        "The yard reported a loss of (3.5) tonnes of gravel. "
        "Add a dose of .5 ml to each tank. "
        "Section 12 covers the winter rules. "
        "The gauge read 12" + ZWSP + ".5 bar at noon. "
        "The cistern holds 12" + NBSP + "500 litres of rain water. "
        "The caf" + "e" + COMBINING_ACUTE + " opens at dawn. "
        "The watch list is called RTAStands for ropes, tar and anchors. "
        "The reading was 4 &minus; 1 degrees on the north wall. "
        "The recipe takes 1" + HALF + " cups of lime. "
        "The levy was 1.200,50 crowns in the old ledger."
    ),
    "cjk": "\u6e2f\u306e\u53f0\u5e33\u306b\u306f\u4e5d\u3064\u306e\u4fc2\u7559\u6240\u304c\u8a18\u3055\u308c\u3066\u3044\u308b\u3002\u591c\u756a\u306f\u6f6e\u306e\u524d\u306b\u7db1\u3092\u8abf\u3079\u308b\u3002",
    "repeats": (
        BELL + " Fishermen listen for it from the outer bank. "
        "At the caf" + E_ACUTE + " they say: " + BELL
        + " Children count the strokes from the sea wall. "
        + BELL + " The ringer keeps a spare rope, dry and coiled."
    ),
    "markers": (
        "@@H1@@ Stores ledger\n"
        "plum jam | 14 jars | shelf B\n"
        "pear chutney | 9 jars | shelf C\n"
        "@@H2@@ Pruning rota\n"
        "The east beds are pruned on the first dry morning of each week.\n"
        "@@H3@@ Notes\n"
        "The cellar door sticks in wet weather and should be lifted, not pushed."
    ),
    "collision": (
        "The kiln deficit was (10.0 kilograms) at the spring count. "
        "The clay reserve stood at 100 kilograms after the delivery. "
        "The glaze order was 1,250 grams, not 12.50 grams."
    ),
    "repair": (
        "The mill wheel turns only when the sluice gate is fully open. "
        "The miller does not grind barley on market days. "
        "Flour sacks may be collected from the loading door after noon. "
        "The upper pond is lower than the weir by about two metres. "
        "The annual output was 4 million loaves in the last census. "
        "The fair opens in May on the upper green. "
        "The beam is 3.50 metres long and rests on two stone piers. "
        "The granary holds 300 sacks of wheat and 45 sacks of rye. "
        "The parish granted a non-exclusive licence for the upper slipway. "
        "The carters who cross the long causeway at low water with loaded wagons "
        "from the salt pans and the lime kilns and the peat cuttings on the far "
        "shore must pay the toll before the evening bell is rung. "
        "The old ford, which the carters used before the bridge was built, is "
        "closed to wagons. "
        "The yard reported a loss of (3.5 tonnes of gravel) in the wet month. "
        "The old slip [closed since the flood] is fenced on both sides."
    ),
    "clauses": (
        "The crew did not load salt, flax, etc. on the first barge before the tide. "
        "The bailiff cannot take, e.g. nets left on the quay overnight by the crews. "
        "The warden did not log the depth &amp; the rope count on the stormy night. "
        "The ferry did not sail; the rope count was logged on the stormy night. "
        "The pilot will not, in fact, board the lugger at the outer buoy. "
        "The pilot was not paid, and the mate signed the ledger at the outer buoy."
    ),
    "table": (
        "Stores received, first quarter\n\n"
        "Item                      Jan     Feb     Mar\n"
        "Lamp oil, refined            40      55      38\n"
        "Rope, tarred hemp,           12      30      18\n"
        "  heavy coil\n"
        "Candles, tallow             200     180     160\n"
        "Sailcloth, bleached,\n"
        "  double width                7       9       4\n"
    ),
    # One sentence per character of the typography tier that "typography"
    # above does not use, then a subscript, two numeric character references
    # and a letter whose case folding is two letters.
    "glyphs": (
        "The label reads " + LOW_DQ + "slow kiln" + REVERSED_DQ + " in red ink. "
        "Wicks are kept in the " + LSQ + "dry" + RSQ + " cupboard by the stair. "
        "The crate is marked " + LOW_SQ + "fragile" + REVERSED_SQ + " on two sides. "
        "See pages 4" + HORIZONTAL_BAR + "9 of the tide log. "
        "The loft is a well" + HYPHEN + "aired room above the sail store. "
        "Each lamp has a slow" + FIGURE_DASH + "burning wick of plaited cotton. "
        "The lantern" + BOM + " was lit at dusk by the pier master. "
        "The net" + ZWNJ + "maker and the sail" + ZWJ + "maker share one bench. "
        "The anchor weighs 7" + FIGURE_SPACE + "kg without its chain. "
        "The rain tank holds 12" + THIN_SPACE + "500 litres when full. "
        "The boiler is topped up with H" + SUB_TWO + "O from the spring. "
        "The cooper&#8217;s mallet hangs beside the smith&#x2019;s tongs. "
        "Die Stra" + SHARP_S + "e zum Hafen ist frei."
    ),
    "edges": (
        "The ferry leaves at 12:30 from the stone pier. "
        "The fee covers repairs and/or storage for one season. "
        "For the limit see field max_depth in the tide log. "
        "The tide gauge rose by +5 cm before dawn. "
        "Sign here: ____ and add the date. "
        "The nettles grew over the net shed by the wall. "
        "Bay 12 5000 kg of ballast was shifted at dawn. "
        "The dial reads rate_-5 at the lower mark."
    ),
    # "The boat leaves the pier in the morning", in a script written without
    # spaces between words.
    "thai": (
        "\u0e40\u0e23\u0e37\u0e2d\u0e2d\u0e2d\u0e01\u0e08\u0e32\u0e01\u0e17\u0e48\u0e32"
        "\u0e15\u0e2d\u0e19\u0e40\u0e0a\u0e49\u0e32"
    ),
    "astral": ANGLER + " " + RED_LAMP + " A second lamp, painted green, marks the slip.",
    # One sentence, so that the alignment score of the claim is exactly 0.65.
    "threshold_edge": (
        "After dawn the warden brought a lamp down the path beside the stream before "
        "hanging it above the wooden gate near the quay"
    ),
    "guards": (
        "The warden did not on that long cold stormy winter night tally the casks in "
        "the lower hold. "
        "The purser did not sleep and on that long cold stormy winter night with the "
        "lamp trimmed low he chose to count the coils of rope in the forward locker. "
        "The crew did not load 3.5 tonnes of salt on the first barge of the week. "
        "The boatmen did not moor at St. Agnes quay before the tide turned at noon. "
        "The crew did not stow hemp, tar, etc. Barrels were lashed on the second raft "
        "before the squall. "
        "The bailiff cannot take, e.g. Navy nets left on the strand overnight by the crews. "
        "The packet never runs after the fog horn has sounded three times. "
        "The lighter left without waiting for the pilot at the long sand bar. "
        "The mill grinds more barley than wheat in a wet year. "
        "The cook was not thanked, whereas the boy scrubbed the galley floor at the turn "
        "of the watch. "
        "The toll keeper does not open the east gate before 6 bells on a market day. "
        "The night warden does not open the sluice gate before the spring tide has "
        "turned at the bar. "
        "The smack can-\nnot sail when the storm cone is hoisted at the head. "
        "The barge ne" + WORD_JOINER + "ver sails before the bell on a feast day. "
        "The hoy is wi" + GRAPHEME_JOINER + "thout a mast until the yard has stepped "
        "the new spar. "
        "The half-decked lugger that brings the mail from the island at the top of "
        "every spring tide in the summer months must wait off the bar for the pilot."
    ),
    # An opening bracket whose partner stands within reach of the aligned
    # span, and one whose partner does not.
    "brackets": (
        "The yard reported a loss of (3.5 tonnes of gravel and of washed river sand "
        "from the pit) in the wet month. "
        "The quarry logged a gain of (7.5 tonnes of chalk and of crushed flint from the "
        "old pit behind the mill) in the dry month."
    ),
    # The first sentence is 21 tokens long: a span may be at most one and a
    # half times as long as the claim.
    "span_limit": (
        "The night boat calls at the coal wharf and the grain quay and the lime "
        "kiln steps before the lock. "
        "The day boat keeps to the far bank."
    ),
    # A wrapped row whose figures stand before the wrapped part of its label.
    "table_wrapped": (
        "Stores received, second quarter\n\n"
        "Item                      Apr     May     Jun\n"
        "Sailcloth, bleached,        7       9       4\n"
        "  double width 2 m\n"
        "Candles, tallow           200     180     160\n"
    ),
    "drift_batch_no": "[Batch no. 5]\n" + ARBOR,
    "drift_no_delay": "There was no delay.\n\n" + ARBOR,
    "drift_control": "[Batch 5]\n" + ARBOR,
}


def _case(case_id: str, source: str, claim: str) -> dict[str, str]:
    return {"id": case_id, "family": case_id[0], "source": source, "claim": claim}


CASES: tuple[dict[str, str], ...] = (
    # -- a: one tier each ---------------------------------------------------
    _case("a-exact-1", "plain", "The harbour ledger lists nine moorings on the east quay."),
    _case("a-exact-3", "wrapped", "Nursery notes for the lower terrace."),
    _case(
        "a-whitespace-wrap-1", "wrapped",
        "The pear trees along the north wall were pruned in the first week, and the "
        "cuttings were stacked beside the compost bays.",
    ),
    _case("a-whitespace-nbsp", "wrapped", "The water butt holds 240 litres when it is full."),
    _case(
        "a-whitespace-nnbsp", "wrapped",
        "A narrow gap of 15 cm is left between the cold frames.",
    ),
    _case(
        "a-whitespace-tab-crlf", "wrapped",
        "The beehives face the morning sun and are sheltered from the west wind by a "
        "hazel hedge.",
    ),
    _case("a-typography-apostrophe", "typography", "The potter's wheel turns"),
    _case(
        "a-typography-en-dash", "typography",
        "wheel turns at 60-120 revolutions a minute",
    ),
    _case(
        "a-typography-curly-quotes", "typography",
        'She said, "the glaze must rest overnight before the second firing."',
    ),
    _case(
        "a-typography-nb-hyphen", "typography",
        "The slip is a well-mixed blend of clay & water.",
    ),
    _case("a-typography-entity", "typography", "a well" + NB_HYPHEN + "mixed blend of clay & water"),
    _case("a-typography-zwsp", "typography", "Each kilnshelf carries twelve bowls"),
    _case(
        "a-typography-soft-hyphen", "typography",
        "the temperature is checked every hour",
    ),
    _case(
        "a-typography-nbsp-entity", "typography",
        "The studio opens at nine o'clock - never earlier.",
    ),
    _case("a-typography-ligature", "typography", "The firing log is kept in the office."),
    _case("a-typography-fraction", "typography", "Mix 1\u20442 cup of ash into the glaze."),
    _case("a-typography-low-double", "glyphs", 'The label reads "slow kiln" in red ink.'),
    _case("a-typography-left-single", "glyphs", "Wicks are kept in the 'dry' cupboard"),
    _case("a-typography-low-single", "glyphs", "The crate is marked 'fragile' on two sides."),
    _case("a-typography-horizontal-bar", "glyphs", "See pages 4-9 of the tide log."),
    _case("a-typography-hyphen-character", "glyphs", "a well-aired room above the sail store"),
    _case("a-typography-figure-dash", "glyphs", "a slow-burning wick of plaited cotton"),
    _case("a-typography-bom", "glyphs", "The lantern was lit at dusk by the pier master."),
    _case(
        "a-typography-joiners", "glyphs", "The netmaker and the sailmaker share one bench."
    ),
    _case("a-whitespace-figure-space", "glyphs", "The anchor weighs 7 kg without its chain."),
    _case("a-whitespace-thin-space", "glyphs", "The rain tank holds 12 500 litres when full."),
    # A subscript is not folded: "H2O" is not what the source says.
    _case(
        "a-typography-subscript-as-digit", "glyphs",
        "The boiler is topped up with H2O from the spring.",
    ),
    _case(
        "a-exact-subscript-kept", "glyphs", "topped up with H" + SUB_TWO + "O from the spring"
    ),
    _case("a-typography-decimal-reference", "glyphs", "The cooper's mallet hangs"),
    _case("a-typography-hex-reference", "glyphs", "beside the smith's tongs"),
    _case("a-case-1", "plain", "THE HARBOUR LEDGER LISTS NINE MOORINGS"),
    _case("a-case-sharp-s", "glyphs", "STRASSE"),
    _case("a-case-sharp-s-sentence", "glyphs", "DIE STRASSE ZUM HAFEN IST FREI."),
    _case(
        "a-case-3", "typography",
        "she said, " + LDQ + "The Glaze must rest overnight before the second firing."
        + RDQ,
    ),
    _case("a-skeleton-1", "plain", "The harbour ledger lists nine moorings, on the east quay"),
    _case(
        "a-skeleton-2", "plain",
        "A cracked bollard was replaced with a cast-iron post in the second week.",
    ),
    _case("a-skeleton-3", "wrapped", "Nursery notes: for the lower terrace"),
    # -- b: every verdict ---------------------------------------------------
    _case("b-grounded-1", "plain", "Visitors may tie up for two nights"),
    _case(
        "b-loose-1", "plain",
        "Visitors may tie up, for two nights, without paying the berth fee",
    ),
    _case(
        "b-stitched-in-order", "ellipsis",
        "The lens is turned by a brass clockwork ... Spare wicks are stored in the dry "
        "cupboard",
    ),
    _case(
        "b-stitched-reversed", "ellipsis",
        "Spare wicks are stored in the dry cupboard ... The lens is turned by a brass "
        "clockwork",
    ),
    _case(
        "b-stitched-three-parts", "ellipsis",
        "The lens is turned by a brass clockwork ... Spare wicks are stored in the dry "
        "cupboard ... The log book is signed by the keeper",
    ),
    _case("b-unlocated-1", "plain", "Seven swans crossed the frozen lake at dawn."),
    _case("b-degenerate-empty", "plain", ""),
    _case("b-degenerate-space", "plain", " "),
    _case("b-degenerate-punctuation", "plain", "?!... --"),
    _case("b-degenerate-quote-pair", "plain", '""'),
    _case("b-degenerate-curly-pair", "typography", LDQ + RDQ),
    _case("b-degenerate-underscores", "edges", "____"),
    _case("b-fraction-present", "typography", HALF),
    _case("b-fraction-absent", "plain", HALF),
    # -- c: ellipsis --------------------------------------------------------
    _case("c-source-dots-1", "ellipsis", "the lamp was trimmed at dusk... and again at midnight"),
    _case(
        "c-source-dots-as-char", "ellipsis",
        "the lamp was trimmed at dusk" + ELLIPSIS + " and again at midnight",
    ),
    _case(
        "c-fragments-8-8", "ellipsis",
        "Spare wicks are stored in the dry cupboard ... The log book is signed by the "
        "keeper",
    ),
    _case(
        "c-fragments-7-8", "ellipsis",
        "The lens is turned by a brass ... Spare wicks are stored in the dry cupboard",
    ),
    _case(
        "c-fragments-8-7", "ellipsis",
        "The lens is turned by a brass clockwork ... Spare wicks are stored in the dry",
    ),
    _case(
        "c-fragments-7-7", "ellipsis",
        "The lens is turned by a brass ... Spare wicks are stored in the dry",
    ),
    _case(
        "c-fragment-not-found", "ellipsis",
        "The lens is turned by a brass clockwork ... the keeper sleeps in the lower room "
        "all winter",
    ),
    _case(
        "c-fragment-short-tail", "ellipsis",
        "Spare wicks are stored in the dry cupboard under the stairs ... but not anymore",
    ),
    _case(
        "c-spaced-dots", "ellipsis",
        "The lens is turned by a brass clockwork . . . Spare wicks are stored in the dry "
        "cupboard",
    ),
    _case(
        "c-bracketed", "ellipsis",
        "The lens is turned by a brass clockwork [...] Spare wicks are stored in the dry "
        "cupboard",
    ),
    _case(
        "c-ellipsis-char", "ellipsis",
        "The lens is turned by a brass clockwork " + ELLIPSIS + " Spare wicks are stored "
        "in the dry cupboard",
    ),
    _case(
        "c-inner-gap-filled", "ellipsis",
        "The relief keeper rows out from the village pier at first light ... and carries "
        "fresh bread and lamp oil for the week ahead",
    ),
    _case(
        "c-inner-gap-short-pieces", "ellipsis",
        "rows out from the village pier at first light ... and carries fresh bread",
    ),
    _case(
        "c-leading-dots", "ellipsis",
        "... the lens is turned by a brass clockwork that must be wound every four hours",
    ),
    _case(
        "c-trailing-dots", "ellipsis",
        "The log book is signed by the keeper at the end of each watch...",
    ),
    _case(
        "c-two-dots", "ellipsis",
        "The lens is turned by a brass clockwork .. Spare wicks are stored in the dry "
        "cupboard",
    ),
    # Six words and two commas: eight tokens, the shortest fragment that counts.
    _case(
        "c-fragment-eight-tokens-six-words", "ellipsis",
        "first light, weather permitting, and carries ... The log book is signed by the "
        "keeper",
    ),
    # -- d: boundaries ------------------------------------------------------
    _case("d-figure-truncated", "figures", "Revenue was 12"),
    _case("d-figure-whole", "figures", "Revenue was 12.5"),
    _case("d-money-truncated", "figures", "$1,000"),
    _case("d-money-truncated-stop", "figures", "$1,000."),
    _case("d-money-whole", "figures", "$1,000.50"),
    _case("d-money-group-only", "figures", "The deposit of $1"),
    _case("d-money-sentence", "figures", "The deposit of $1,000 was returned in full."),
    _case("d-footnote-before", "figures", "The pier was closed for repairs."),
    _case("d-footnote-with-number", "figures", "The pier was closed for repairs.3"),
    _case("d-footnote-number-leads", "figures", "3 It reopened in 2021"),
    _case("d-footnote-after", "figures", "It reopened in 2021"),
    _case("d-footnote-superscript", "figures", "It reopened in 2021" + SUPER_ONE),
    _case("d-list-item", "figures", "coil the rope"),
    _case("d-list-number-leads", "figures", "1. coil the rope"),
    _case("d-list-number-trails", "figures", "coil the rope 2"),
    _case("d-list-without-numbers", "figures", "coil the rope, check the lamp, log the depth"),
    _case("d-compound-tail", "figures", "exclusive licence"),
    _case("d-compound-whole", "figures", "non-exclusive licence"),
    _case("d-compound-head", "figures", "granted a non"),
    _case("d-junction-upper", "figures", "Any vessel that stays past noon pays double."),
    _case("d-junction-lower", "figures", "Late mooring fees"),
    _case("d-junction-across", "figures", "feesAny vessel"),
    _case("d-sign-currency-dropped", "figures", "$40 at the close"),
    _case("d-sign-currency-kept", "figures", "a balance of -$40 at the close"),
    _case("d-sign-currency-claim-drops", "figures", "The account showed a balance of $40 at the close."),
    _case("d-sign-bare-dropped", "figures", "5 cm overnight"),
    _case("d-sign-bare-kept", "figures", "fell by -5 cm overnight"),
    _case("d-sign-bare-claim-drops", "figures", "The tide gauge fell by 5 cm overnight."),
    _case("d-sign-bare-minus-char", "figures", "fell by \u22125 cm overnight"),
    _case("d-parenthesis-inner", "figures", "3.5"),
    _case("d-parenthesis-whole", "figures", "a loss of (3.5) tonnes of gravel"),
    _case("d-parenthesis-claim-drops", "figures", "The yard reported a loss of 3.5 tonnes of gravel."),
    _case("d-decimal-dropped-point", "figures", "5 ml to each tank"),
    _case("d-decimal-leading", "figures", "a dose of .5 ml"),
    _case("d-decimal-with-zero", "figures", "Add a dose of 0.5 ml to each tank."),
    _case("d-digit-prefix", "figures", "Section 1"),
    _case("d-format-control-hides-nothing", "figures", "The gauge read 12"),
    _case("d-format-control-whole", "figures", "The gauge read 12.5 bar at noon."),
    _case("d-grouped-space-head", "figures", "The cistern holds 12"),
    _case("d-grouped-space-tail", "figures", "500 litres of rain water"),
    _case("d-grouped-space-whole", "figures", "The cistern holds 12 500 litres of rain water."),
    _case("d-combining-mark-clipped", "figures", "The cafe"),
    _case("d-combining-mark-whole", "figures", "The cafe" + COMBINING_ACUTE + " opens at dawn."),
    _case("d-combining-mark-precomposed", "figures", "The caf" + E_ACUTE + " opens at dawn."),
    _case("d-junction-initials-tail", "figures", "Stands for ropes, tar and anchors."),
    _case("d-junction-initials-head", "figures", "The watch list is called RTA"),
    _case("d-entity-inside", "figures", "minus"),
    _case("d-entity-whole", "figures", "The reading was 4 &minus; 1 degrees"),
    _case("d-entity-as-hyphen", "figures", "The reading was 4 - 1 degrees on the north wall."),
    _case("d-fraction-touching-digit", "figures", "The recipe takes 1" + HALF + " cups of lime."),
    _case("d-fraction-clipped", "figures", "The recipe takes 1"),
    _case(
        "d-fraction-as-eleven-halves", "figures",
        "The recipe takes 11" + FRACTION_SLASH + "2 cups of lime.",
    ),
    _case("d-fraction-dropped", "figures", "The recipe takes 1 cups of lime."),
    _case("d-grouping-foreign-whole", "figures", "The levy was 1.200,50 crowns in the old ledger."),
    _case("d-grouping-foreign-near-miss", "figures", "The levy was 1.200,50 crowns in the ledger."),
    _case("d-grouping-foreign-changed", "figures", "The levy was 1.200,5 crowns in the old ledger."),
    _case("d-unsegmented-word", "cjk", "\u4fc2\u7559\u6240"),
    _case("d-unsegmented-inside-run", "cjk", "\u4e5d\u3064\u306e\u4fc2\u7559"),
    _case("d-unsegmented-thai-inside-run", "thai", "\u0e2d\u0e2d\u0e01\u0e08\u0e32\u0e01"),
    _case("d-unsegmented-thai-whole", "thai", SOURCES["thai"]),
    _case("d-time-hour", "edges", "The ferry leaves at 12"),
    _case("d-time-minutes", "edges", "30 from the stone pier"),
    _case("d-time-whole", "edges", "The ferry leaves at 12:30"),
    _case("d-slash-head", "edges", "The fee covers repairs and"),
    _case("d-slash-tail", "edges", "or storage for one season"),
    _case("d-slash-whole", "edges", "repairs and/or storage"),
    _case("d-underscore-head", "edges", "see field max"),
    _case("d-underscore-tail", "edges", "depth in the tide log"),
    _case("d-underscore-whole", "edges", "see field max_depth"),
    _case("d-sign-plus-dropped", "edges", "5 cm before dawn"),
    _case("d-sign-plus-kept", "edges", "rose by +5 cm before dawn"),
    # A hyphen after an underscore or a full stop is not read as a sign.
    _case("d-hyphen-after-underscore", "edges", "5 at the lower mark"),
    _case("d-grouped-thin-space-head", "glyphs", "The rain tank holds 12"),
    _case("d-grouped-thin-space-tail", "glyphs", "500 litres when full"),
    # A space before four digits is not a digit group.
    _case("d-space-before-four-digits-head", "edges", "Bay 12"),
    _case("d-space-before-four-digits-tail", "edges", "5000 kg of ballast"),
    # The first "net" stands inside "nettles"; the search goes on to the word.
    _case("d-later-occurrence", "edges", "net"),
    _case("d-later-occurrence-case", "edges", "NET"),
    # -- e: repeats ---------------------------------------------------------
    _case("e-repeat-verbatim", "repeats", BELL),
    _case("e-repeat-case", "repeats", BELL.upper()),
    _case("e-repeat-accent", "repeats", "At the caf" + E_ACUTE + " they say"),
    _case("e-repeat-accent-dropped", "repeats", "At the cafe they say: " + BELL),
    _case("e-repeat-third-context", "repeats", BELL + " The ringer keeps a spare rope"),
    _case("e-repeat-loose", "repeats", "The bell is rung twice, at the turn of the tide."),
    # Offsets count code points: the first character of this source is one.
    _case("e-astral-exact", "astral", RED_LAMP),
    _case("e-astral-case", "astral", RED_LAMP.upper()),
    _case("e-astral-with-symbol", "astral", ANGLER + " The red lamp"),
    _case("e-astral-near-miss", "astral", "The red lamp hangs above the net loft."),
    # -- f: markers ---------------------------------------------------------
    _case("f-row-1", "markers", "plum jam 14 jars shelf B"),
    _case("f-row-cells", "markers", "jam 14 jars"),
    _case("f-row-with-separators", "markers", "plum jam | 14 jars | shelf B"),
    _case("f-heading-and-row", "markers", "Stores ledger plum jam"),
    _case("f-heading-skipped", "markers", "shelf C Pruning rota"),
    _case("f-heading-claimed", "markers", "@@H2@@ Pruning rota"),
    _case("f-body", "markers", "The east beds are pruned on the first dry morning of each week."),
    _case(
        "f-marker-digit-claimed", "markers",
        "@@H2@@ The east beds are pruned on the first dry morning of each week.",
    ),
    _case(
        "f-marker-digit-other-heading", "markers",
        "@@H3@@ The east beds are pruned on the first dry morning of each week.",
    ),
    _case(
        "f-marker-digit-near-miss", "markers",
        "@@H2@@ The east beds are pruned on the first dry morning of every week.",
    ),
    _case(
        "f-near-miss-without-marker", "markers",
        "The east beds are pruned on the first dry morning of every week.",
    ),
    _case(
        "f-row-near-miss", "markers",
        "plum jam 14 jars on shelf B and pear chutney 9 jars on shelf C",
    ),
    _case("f-row-changed-figure", "markers", "plum jam 41 jars shelf B"),
    # -- g: skeleton figure collision ---------------------------------------
    _case("g-collision-drops-brackets", "collision", "The kiln deficit was 100 kilograms"),
    _case(
        "g-collision-drops-brackets-long", "collision",
        "The kiln deficit was 100 kilograms at the spring count.",
    ),
    _case("g-collision-adds-brackets", "collision", "The clay reserve stood at (10.0 kilograms)"),
    _case(
        "g-collision-adds-brackets-long", "collision",
        "The clay reserve stood at (10.0 kilograms) after the delivery.",
    ),
    _case("g-collision-moved-point", "collision", "The glaze order was 12.50 grams"),
    _case("g-no-collision-verbatim", "collision", "The kiln deficit was (10.0 kilograms)"),
    _case("g-no-collision-punctuation", "collision", "The clay reserve stood at 100 kilograms, after the delivery"),
    # -- h: repair ----------------------------------------------------------
    _case(
        "h-cosmetic-dropped-word", "repair",
        "The mill wheel turns only when the sluice gate is open.",
    ),
    _case(
        "h-cosmetic-swapped-word", "repair",
        "The mill wheel turns only while the sluice gate is fully open.",
    ),
    _case(
        "h-cosmetic-two-edits", "repair",
        "The mill wheel spins only if the sluice gate is fully open.",
    ),
    _case(
        "h-cosmetic-three-edits", "repair",
        "The big mill wheel spins only if the main sluice gate is fully open.",
    ),
    _case(
        "h-cosmetic-shortened-front", "repair",
        "wheel turns only when the sluice gate is completely open",
    ),
    _case(
        "h-cosmetic-two-sentences", "repair",
        "The mill wheel turns only when the sluice gate is fully open and the miller "
        "does not grind barley on market days.",
    ),
    _case(
        "h-normalized-case", "repair",
        "the mill wheel turns only when the sluice gate is fully open.",
    ),
    _case("h-normalized-whitespace", "repair", "The fair opens in May\non the upper  green."),
    _case(
        "h-normalized-typography", "typography",
        "The slip is a well-mixed blend of clay & water.",
    ),
    _case(
        "h-digit-changed", "repair",
        "The granary holds 800 sacks of wheat and 45 sacks of rye.",
    ),
    _case(
        "h-digit-swapped", "repair",
        "The granary holds 45 sacks of wheat and 300 sacks of rye.",
    ),
    _case(
        "h-digit-added", "repair",
        "The granary holds 300 sacks of wheat and 45 sacks of rye and 12 of oats.",
    ),
    _case(
        "h-digit-dropped", "repair",
        "The granary holds sacks of wheat and 45 sacks of rye.",
    ),
    _case(
        "h-negation-dropped", "repair",
        "The miller does grind barley on market days.",
    ),
    _case(
        "h-negation-added", "repair",
        "Flour sacks may not be collected from the loading door after noon.",
    ),
    _case(
        "h-negation-contraction-below-threshold", "repair",
        "The miller doesn't grind barley on market days.",
    ),
    _case(
        "h-negation-contraction", "guards",
        "The night warden doesn't open the sluice gate before the spring tide has turned "
        "at the bar.",
    ),
    _case(
        "h-negation-line-break", "guards",
        "The smack cannot sail when the black storm cone is hoisted at the head.",
    ),
    _case(
        "h-negation-word-joiner", "guards",
        "The barge never sails before the bell on a holy feast day.",
    ),
    _case(
        "h-negation-grapheme-joiner", "guards",
        "The hoy is without a mast until the yard has stepped the new main spar.",
    ),
    # A negation before a clipped span counts when it stands at most twelve
    # words before it.
    _case("h-negation-eight-words-back", "guards", "tally the casks in the dark lower hold"),
    _case(
        "h-negation-far-back", "guards", "count the coils of rope in the damp forward locker"
    ),
    _case(
        "h-negation-before-decimal", "guards",
        "tonnes of salt on the first river barge of the week",
    ),
    _case(
        "h-negation-never-clipped", "guards",
        "runs after the loud fog horn has sounded three times",
    ),
    _case(
        "h-negation-without-clipped", "guards",
        "waiting for the pilot at the long outer sand bar",
    ),
    _case(
        "h-negation-clipped-start", "repair",
        "grind barley on market days",
    ),
    _case(
        "h-modal-hardened", "repair",
        "Flour sacks will be collected from the loading door after noon.",
    ),
    _case(
        "h-direction-reversed", "repair",
        "The upper pond is higher than the weir by about two metres.",
    ),
    _case(
        "h-direction-kept", "repair",
        "The upper pond is lower than the weir by two metres.",
    ),
    # A direction word the claim leaves out is allowed; one it adds is not.
    _case(
        "h-direction-dropped", "repair",
        "The upper pond is than the weir by about two metres.",
    ),
    _case(
        "h-direction-more-dropped", "guards", "The mill grinds barley and wheat in a wet year."
    ),
    _case(
        "h-scale-changed", "repair",
        "The annual output was 4 billion loaves in the last census.",
    ),
    _case(
        "h-scale-trillion", "repair",
        "The annual output was 4 trillion loaves in the last census.",
    ),
    _case(
        "h-scale-thousand", "repair",
        "The annual output was 4 thousand loaves in the last census.",
    ),
    _case(
        "h-scale-dropped", "repair",
        "The annual output was 4 loaves in the last census.",
    ),
    _case(
        "h-scale-added", "repair",
        "The granary holds 300 thousand sacks of wheat and 45 sacks of rye.",
    ),
    _case(
        "h-span-guard-long-gap", "repair",
        "The carters who cross the long causeway at low water with loaded wagons must "
        "pay the toll before the evening bell is rung.",
    ),
    _case(
        "h-long-gap-ellipsis", "repair",
        "The carters who cross the long causeway at low water with loaded wagons ... "
        "must pay the toll before the evening bell is rung.",
    ),
    _case(
        "h-span-shortened", "repair",
        "The old ford, which the carters used before the bridge was built and paved, "
        "was closed.",
    ),
    _case(
        "h-boundary-guard", "repair",
        "exclusive licence for the upper slipway",
    ),
    _case(
        "h-boundary-whole", "repair",
        "a non-exclusive licence for the upper slipway",
    ),
    # Two guards object; the refusal names the first in the order numeric,
    # polarity, span, boundary.
    _case(
        "h-two-guards-numeric-polarity", "guards",
        "The toll keeper does open the east gate before 9 bells on a market day.",
    ),
    _case(
        "h-two-guards-span-boundary", "guards",
        "decked lugger that brings the mail from the island must wait off the bar for the "
        "pilot",
    ),
    # A claim of 13 tokens against the span of 21 (more than 19.5), and a
    # claim of 14 tokens against it (not more than 21).
    _case(
        "h-span-expansion-over-limit", "span_limit",
        "The night boat calls at the lime kiln steps before the lock.",
    ),
    _case(
        "h-span-expansion-at-limit", "span_limit",
        "The night boat calls at the old lime kiln steps before the lock.",
    ),
    _case(
        "h-score-equals-threshold", "threshold_edge",
        "After dawn the keeper carried a lantern along the narrow path beside the river "
        "before hanging it above the painted gate near the quay",
    ),
    _case(
        "h-below-threshold", "repair",
        "Flour sacks may be stacked in the barn until the carter comes at dusk.",
    ),
    _case("h-no-candidate", "repair", "Seven swans crossed the frozen lake at dawn."),
    _case("h-may-kept", "repair", "The fair opens in May on the green."),
    _case("h-may-dropped", "repair", "The fair opens on the upper green."),
    _case("h-may-as-modal", "repair", "The fair may open on the upper green."),
    _case(
        "h-decimal-zero-dropped", "repair",
        "The beam is 3.5 metres long and rests on two stone piers.",
    ),
    _case(
        "h-decimal-changed", "repair",
        "The beam is 3.05 metres long and rests on two stone piers.",
    ),
    _case(
        "h-bracket-extended", "repair",
        "The yard reported a loss of 3.5 tonnes in the wet month.",
    ),
    _case("h-bracket-extended-short", "repair", "The yard reported a loss of 3.5 tonnes"),
    _case(
        "h-bracket-square", "repair",
        "The old slip, closed since the flood, is fenced on both sides.",
    ),
    _case(
        "h-bracket-opener-restored", "repair",
        "closed since the flood is fenced on both sides.",
    ),
    # An unbalanced bracket is extended to a partner at most 48 characters away.
    _case(
        "h-bracket-partner-near", "brackets", "The yard reported a loss of 3.5 tonnes of gravel"
    ),
    _case(
        "h-bracket-partner-far", "brackets", "The quarry logged a gain of 7.5 tonnes of chalk"
    ),
    # A stop before a lower-case word does not end the clause ...
    _case(
        "h-clause-stop-before-lower-case-1", "clauses",
        "on the first barge before the high tide",
    ),
    _case(
        "h-clause-stop-before-lower-case-2", "clauses",
        "nets left on the quay all night by the crews",
    ),
    # ... and before a capital it does, except after a title or an initialism.
    _case(
        "h-clause-title-capital", "guards", "Agnes quay before the high tide turned at noon"
    ),
    _case(
        "h-clause-etc-capital", "guards",
        "Barrels were lashed on the second raft before the first squall",
    ),
    _case(
        "h-clause-initialism-capital", "guards",
        "Navy nets left on the strand all night by the crews",
    ),
    _case(
        "h-clause-whereas", "guards",
        "the boy scrubbed the whole galley floor at the turn of the watch",
    ),
    _case(
        "h-clause-entity", "clauses",
        "the rope count on the storm night",
    ),
    _case(
        "h-clause-semicolon", "clauses",
        "the rope count was logged on the storm night",
    ),
    _case(
        "h-clause-parenthetical-comma", "clauses",
        "board the lugger at the outer mark buoy",
    ),
    _case(
        "h-clause-comma-and-subject", "clauses",
        "the mate signed the big ledger at the outer buoy",
    ),
    _case("h-table-row", "table", "Lamp oil, refined 40 55 38"),
    _case("h-table-row-wrapped", "table", "Rope, tarred hemp, heavy coil 12 30 18"),
    _case("h-table-row-wrapped-label-last", "table", "Sailcloth, bleached, double width 7 9 4"),
    _case(
        "h-table-row-values-first", "table_wrapped",
        "Sailcloth, bleached, double width 2 m 7 9 4",
    ),
    _case("h-table-row-figures-swapped", "table", "Candles, tallow 200 160 180"),
    _case("h-table-row-prefix", "table", "Candles, tallow 200 180"),
    _case("h-table-row-truncated-figure", "table", "Candles, tallow 20"),
    _case(
        "h-quotation-straight", "repair",
        '"The miller does not grind barley on market days."',
    ),
    _case(
        "h-quotation-curly", "repair",
        LDQ + "The miller does not grind barley on market days." + RDQ,
    ),
    _case(
        "h-quotation-single", "repair",
        "'The fair opens in May on the upper green.'",
    ),
    _case(
        "h-quotation-with-stop-outside", "repair",
        '"The fair opens in May on the upper green".',
    ),
    _case(
        "h-edge-ellipsis-trailing", "repair",
        "The miller does not grind barley on market days...",
    ),
    _case(
        "h-edge-ellipsis-leading", "repair",
        "... the sluice gate is fully open.",
    ),
    _case(
        "h-edge-ellipsis-both", "repair",
        ELLIPSIS + " may be collected from the loading door after noon " + ELLIPSIS,
    ),
    _case(
        "h-edge-ellipsis-in-quotes", "repair",
        '"The upper pond is lower than the weir by about two metres ..."',
    ),
    _case(
        "h-terminal-stop-added", "repair",
        "The upper pond is lower than the weir.",
    ),
    _case(
        "h-salvage-kept-first", "repair",
        "The mill wheel turns only when the sluice gate is fully open ... and the miller "
        "sleeps until the harvest moon has set",
    ),
    _case(
        "h-salvage-kept-second", "repair",
        "The miller sleeps until the harvest moon has set ... The granary holds 300 "
        "sacks of wheat and 45 sacks of rye",
    ),
    _case(
        "h-salvage-nothing-grounded", "repair",
        "The miller sleeps until the harvest moon has set ... and the wheel is locked "
        "with an iron pin",
    ),
    # -- p: the drift probes and their control -------------------------------
    _case("p-drift-batch-no", "drift_batch_no", ARBOR[0].upper() + ARBOR[1:] + "."),
    _case("p-drift-no-delay", "drift_no_delay", ARBOR[0].upper() + ARBOR[1:] + "."),
    _case("p-drift-control", "drift_control", ARBOR[0].upper() + ARBOR[1:] + "."),
    _case("p-drift-batch-no-verbatim", "drift_batch_no", ARBOR),
    _case("p-drift-no-delay-verbatim", "drift_no_delay", ARBOR),
)


def _nth(text: str, needle: str, occurrence: int) -> tuple[int, int]:
    start = -1
    for _ in range(occurrence):
        start = text.index(needle, start + 1)
    return start, start + len(needle)


def _span_case(
    case_id: str, source: str, claim: str, start: int, end: int
) -> dict[str, Any]:
    return {
        "id": case_id, "family": "e", "source": source, "claim": claim,
        "start": start, "end": end,
    }


_FIRST = _nth(SOURCES["repeats"], BELL, 1)
_SECOND = _nth(SOURCES["repeats"], BELL, 2)
_THIRD = _nth(SOURCES["repeats"], BELL, 3)
_LISTEN = _nth(SOURCES["repeats"], "Fishermen listen for it from the outer bank.", 1)
_RED_LAMP = _nth(SOURCES["astral"], RED_LAMP, 1)
_HOUR = _nth(SOURCES["edges"], "12", 1)
_NET_IN_NETTLES = _nth(SOURCES["edges"], "net", 1)
_NET = _nth(SOURCES["edges"], "net", 2)
_STRASSE = _nth(SOURCES["glyphs"], "Stra" + SHARP_S + "e", 1)

#: Offset-bound checks (``verify_at``).  Offsets are characters, not bytes: an
#: accented letter sits before the second copy.
SPAN_CASES: tuple[dict[str, Any], ...] = (
    _span_case("e-at-first", "repeats", BELL, *_FIRST),
    _span_case("e-at-second", "repeats", BELL, *_SECOND),
    _span_case("e-at-third", "repeats", BELL, *_THIRD),
    _span_case("e-at-second-padded-end", "repeats", BELL, _SECOND[0], _SECOND[1] + 1),
    _span_case("e-at-second-padded-start", "repeats", BELL, _SECOND[0] - 1, _SECOND[1]),
    _span_case("e-at-second-shifted", "repeats", BELL, _SECOND[0] + 1, _SECOND[1] + 1),
    _span_case("e-at-second-case", "repeats", BELL.lower(), *_SECOND),
    _span_case(
        "e-at-second-loose", "repeats",
        "The bell is rung twice, at the turn of the tide.", *_SECOND,
    ),
    _span_case(
        "e-at-second-loose-span", "repeats",
        "The bell is rung twice, at the turn of the tide", _SECOND[0], _SECOND[1] - 1,
    ),
    _span_case("e-at-other-text", "repeats", BELL, *_LISTEN),
    _span_case(
        "e-at-absent", "repeats", "The harbour master sold the bell for scrap.", *_SECOND
    ),
    _span_case(
        "e-at-ellipsis", "repeats",
        "The bell is rung twice ... at the turn of the tide.", *_SECOND,
    ),
    _span_case("e-at-degenerate", "repeats", "...", *_SECOND),
    # After a character outside the Basic Multilingual Plane the code point
    # offsets (2 to 39) and the UTF-16 offsets (3 to 40) part.
    _span_case("e-at-astral", "astral", RED_LAMP, *_RED_LAMP),
    _span_case(
        "e-at-astral-utf16-offsets", "astral", RED_LAMP, _RED_LAMP[0] + 1, _RED_LAMP[1] + 1
    ),
    _span_case("e-at-astral-case", "astral", RED_LAMP.lower(), *_RED_LAMP),
    _span_case("e-at-time-hour", "edges", "12", *_HOUR),
    _span_case("e-at-inside-word", "edges", "net", *_NET_IN_NETTLES),
    _span_case("e-at-later-occurrence", "edges", "net", *_NET),
    _span_case("e-at-sharp-s", "glyphs", "STRASSE", *_STRASSE),
    # Offsets the call refuses: the error type and message are recorded.
    _span_case("e-at-empty-span", "repeats", BELL, 5, 5),
    _span_case("e-at-past-end", "repeats", BELL, 0, len(SOURCES["repeats"]) + 1),
    _span_case("e-at-negative", "repeats", BELL, -1, 10),
    _span_case("e-at-fractional-offset", "repeats", BELL, 0.0, 47),
    _span_case("e-at-boolean-offset", "repeats", BELL, False, 47),
)


def policies() -> dict[str, Policy]:
    """The four policies every case is verified under."""
    return {
        "strict": STRICT,
        "default": DEFAULT,
        "permissive": PERMISSIVE,
        "default_marked": dataclasses.replace(DEFAULT, marker_pattern=MARKER_PATTERN),
    }


#: Repair runs over every case: ``(name, changes applied to DEFAULT)``.
REPAIR_RUNS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("substitute_default_threshold", {}),
    ("substitute_0.90", {"repair_threshold": 0.9}),
    ("annotate_default_threshold", {"repair_mode": "annotate"}),
)

#: Repair runs over some cases only: ``(name, base policy, id prefixes, changes)``.
EXTRA_REPAIR_RUNS: tuple[tuple[str, str, tuple[str, ...], dict[str, Any]], ...] = (
    # A policy that accepts the skeleton tier must still refuse the collision.
    (
        "substitute_accept_skeleton", "default",
        ("g-", "a-skeleton", "h-quotation", "h-edge-ellipsis"),
        {"accept_through": "skeleton", "allow_unsound": True},
    ),
    (
        "substitute_salvage", "default",
        ("b-stitched", "c-", "h-salvage", "h-edge-ellipsis", "h-long-gap"),
        {"salvage_policy": "longest_grounded"},
    ),
    (
        "annotate_salvage", "default",
        ("b-stitched", "c-", "h-salvage", "h-edge-ellipsis", "h-long-gap"),
        {"salvage_policy": "longest_grounded", "repair_mode": "annotate"},
    ),
    ("substitute_marked", "default", ("f-",), {"marker_pattern": MARKER_PATTERN}),
    # What the two content guards hold back: the same claims with both off.
    (
        "substitute_guards_off", "default",
        ("h-digit", "h-negation", "h-modal", "h-direction", "h-scale", "h-may", "h-clause",
         "h-two-guards", "p-drift"),
        {"numeric_guard": False, "polarity_guard": False},
    ),
    # STRICT and PERMISSIVE verify only: nothing is rewritten, no threshold.
    ("strict_repair_off", "strict", ("a-", "g-"), {}),
    ("permissive_repair_off", "permissive", ("a-", "g-"), {}),
)


def repair_policy(changes: dict[str, Any], base: str = "default") -> Policy:
    start = {"default": DEFAULT, "strict": STRICT, "permissive": PERMISSIVE}[base]
    return dataclasses.replace(start, **changes) if changes else start


def repair_runs() -> list[tuple[str, Policy, tuple[dict[str, str], ...]]]:
    """Every repair run with its policy and the cases it covers."""
    runs = [(name, repair_policy(changes), CASES) for name, changes in REPAIR_RUNS]
    for name, base, prefixes, changes in EXTRA_REPAIR_RUNS:
        cases = tuple(case for case in CASES if case["id"].startswith(prefixes))
        runs.append((name, repair_policy(changes, base), cases))
    return runs


#: Case ids named by the acceptance tests, with the outcome 1.1.0 gives them
#: under ``substitute_default_threshold``: ``(action, stage)``.
PINNED_REPAIRS: dict[str, tuple[str, str]] = {
    "p-drift-batch-no": ("rejected", "polarity_guard"),
    "p-drift-no-delay": ("rejected", "polarity_guard"),
    "p-drift-control": ("substituted", "alignment"),
    "c-inner-gap-filled": ("substituted", "alignment"),
    # The score equals the default threshold, and `>=` accepts it.
    "h-score-equals-threshold": ("substituted", "alignment"),
}

#: Certificates that the generator checks before it writes the fixture, under
#: DEFAULT: ``(verdict, tier, start, end)``.
PINNED_CERTIFICATES: dict[str, tuple[str, str | None, int | None, int | None]] = {
    "e-astral-exact": ("grounded", "exact", 2, 39),
    "d-later-occurrence": ("grounded", "exact", *_NET),
    "d-time-hour": ("unlocated", None, None, None),
    "a-case-sharp-s": ("grounded", "case", *_STRASSE),
    "a-typography-subscript-as-digit": ("unlocated", None, None, None),
}


CALIBRATION_SETS = (
    "independent_59", "independent_58", "one_group_12", "paired_groups_60", "mixed_120",
    "independent_59_five_decimals",
)


def calibration_examples(kind: str = "independent_59") -> list[dict[str, Any]]:
    """Synthetic labelled repairs: ``{"score", "faithful", "group"}`` records.

    ``independent_59``  59 faithful examples, one per group: the smallest set
                        that certifies a threshold at alpha = delta = 0.05.
    ``independent_58``  one fewer: the risk test cannot pass.
    ``one_group_12``    twelve faithful examples that share one group.
    ``paired_groups_60``  sixty faithful examples, two per group.
    ``mixed_120``       120 examples, one per group, the six lowest unfaithful.
    ``independent_59_five_decimals``  as the first set, with scores that have
                        five decimals, so a rounded threshold differs from it.
    """
    if kind == "independent_59":
        return [
            {"score": (700 + 5 * i) / 1000, "faithful": True, "group": "doc-{:03d}".format(i)}
            for i in range(59)
        ]
    if kind == "independent_58":
        return calibration_examples("independent_59")[:58]
    if kind == "one_group_12":
        return [
            {"score": (800 + 10 * i) / 1000, "faithful": True, "group": "doc-000"}
            for i in range(12)
        ]
    if kind == "paired_groups_60":
        return [
            {
                "score": (700 + 5 * i) / 1000,
                "faithful": True,
                "group": "doc-{:03d}".format(i // 2),
            }
            for i in range(60)
        ]
    if kind == "mixed_120":
        return [
            {"score": (400 + 5 * i) / 1000, "faithful": i >= 6, "group": "doc-{:03d}".format(i)}
            for i in range(120)
        ]
    if kind == "independent_59_five_decimals":
        return [
            {
                "score": (70003 + 499 * i) / 100000,
                "faithful": True,
                "group": "doc-{:03d}".format(i),
            }
            for i in range(59)
        ]
    raise ValueError("unknown calibration example set {!r}".format(kind))


# --------------------------------------------------------------------------
# rule sweeps: one character or one word at a time, in a fixed sentence
# --------------------------------------------------------------------------

#: Characters put between two letters, between two figures and before a
#: figure.  The list holds every character that the typography tier rewrites
#: or that a boundary rule of 1.1.0 names, and neighbours of them that no
#: rule names.
SWEEP_CHARACTERS: tuple[str, ...] = (
    # ASCII punctuation and the space
    " ", "-", "+", "/", "_", ".", ",", ":", ";", "'", "=", "~", "*", "&", "#", "%",
    # Latin-1
    "\u00a0", "\u00ad", "\u00b1", "\u00b2", "\u00b7", "\u00bd", "\u00d7",
    # combining grapheme joiner, Arabic separators
    "\u034f", "\u066b", "\u066c",
    # general punctuation: spaces
    "\u2002", "\u2003", "\u2007", "\u2008", "\u2009", "\u200a", "\u202f", "\u205f",
    # general punctuation: zero width
    "\u200b", "\u200c", "\u200d", "\u2060", "\ufeff",
    # general punctuation: hyphens, dashes, bars
    "\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015", "\u2043",
    # general punctuation: quotation marks, primes, dots
    "\u2018", "\u2019", "\u201a", "\u201b", "\u201c", "\u201d", "\u201e", "\u201f",
    "\u2032", "\u2033", "\u2024", "\u2026", "\u2027",
    # slashes, minus and other operators
    "\u2044", "\u2212", "\u2215", "\u2219", "\u2236",
    # subscripts, circled digit, ligature
    "\u2082", "\u2460", "\ufb01",
    # small and fullwidth forms
    "\ufe63", "\uff0b", "\uff0d", "\uff0e", "\uff0f", "\uff11", "\uff1a", "\uff3f",
    # ideographic space
    "\u3000",
)

#: Words put before a clipped span, taken out of a claim and added to a
#: claim.  The list holds the watched words of 1.1.0
#: (``DEFAULT_POLARITY_TOKENS``), its four scale words, and words that no rule
#: of 1.1.0 names.
SWEEP_WORDS: tuple[str, ...] = (
    "not", "no", "never", "cannot", "nor", "none", "neither", "without", "unable",
    "fail", "fails", "failed", "except", "unless", "nothing", "cease", "ceased",
    "decline", "declined", "absent", "lack", "lacks",
    "may", "might", "could", "would", "should", "will", "shall", "must", "likely",
    "unlikely", "possible", "expects", "expect", "believes", "believe", "anticipates",
    "anticipate", "guarantees", "guarantee",
    "less", "more", "minimum", "maximum", "insufficient", "sufficient", "inability",
    "ability", "increase", "increased", "decrease", "decreased", "higher", "lower",
    "million", "billion", "thousand", "trillion",
    "hundred", "dozen", "always", "often", "seldom", "hardly", "nobody", "refuse",
    "can", "did", "fewer", "greater", "least", "most", "above", "below",
)

#: Abbreviations put, with a full stop, before a capitalised word.
SWEEP_ABBREVIATIONS: tuple[str, ...] = (
    "Dr", "Mr", "Mrs", "Ms", "Prof", "Sr", "Jr", "St", "vs", "etc",
    "Capt", "Rev", "Co", "Ltd", "Mt", "Messrs",
)

#: Words put after a comma that follows a negated clause.
SWEEP_CLAUSE_OPENERS: tuple[str, ...] = (
    "but", "yet", "whereas",
    "and i", "and you", "and he", "and she", "and it", "and we", "and they", "and there",
    "and the", "and a", "and an", "and this", "and that", "and these", "and those",
    "and our", "and their", "and its", "and his", "and her",
    "and", "or", "so", "while", "although", "and then", "and my", "and some", "then",
)

#: The sentences of the sweeps.  ``{c}`` is the character, ``{w}`` the word.
SWEEP_TEMPLATES: dict[str, dict[str, str]] = {
    # characters: verification under DEFAULT
    "between_letters": {"source": "x tar{c}pit y", "head": "tar", "tail": "pit"},
    "between_figures": {"source": "x 12{c}345 y", "head": "12", "tail": "345"},
    "before_figure": {"source": "fell by {c}7 cm", "claim": "7 cm"},
    # words: repair under DEFAULT at the default threshold
    "word_before_clipped_span": {
        "source": "The crew {w} load salt and flax on the first barge before the tide.",
        "claim": "load salt and flax on the first river barge before the tide",
    },
    "word_left_out": {
        "source": "The mill grinds {w} barley than wheat in a wet year.",
        "claim": "The mill grinds barley than wheat in a wet year.",
    },
    "word_added": {
        "source": "The fund holds 4 crowns in the vault at the quay.",
        "claim": "The fund holds 4 {w} crowns in the vault at the quay.",
    },
    "abbreviation_before_capital": {
        "source": "The crew did not moor at {w}. Agnes quay before the tide turned at noon.",
        "claim": "Agnes quay before the high tide turned at noon",
    },
    "clause_opener_after_comma": {
        "source": "The pilot was not paid, {w} signed the ledger at the outer buoy.",
        "claim": "signed the big ledger at the outer buoy",
    },
}


#: Evidence cells of an export that 1.1.0 counts as missing evidence, and
#: cells that it counts as evidence although they resemble one of those.
EVIDENCE_PLACEHOLDERS: tuple[str, ...] = (
    "null", "none", "n/a", "n.a.", "na", "nan", "-", "?", "not found", "none found",
    "not available", "missing", "no evidence", '""', "''",
    "N/A", "None", " Not Found ", "", "   ", ZWSP, WORD_JOINER + BOM, GRAPHEME_JOINER,
    "[]", "{}", '[""]', "[null]", '["n/a", "-"]', '{"quote": "missing"}',
)
EVIDENCE_NOT_PLACEHOLDERS: tuple[str, ...] = (
    "unknown", "n/a yet", "nil", "--", "??", "not found in the log", "0", "[0]",
    '["a spare rope"]', "[the quay] was closed", "'", "x" + ZWSP,
)


def corpus_digest() -> str:
    """SHA-256 of everything the fixture depends on in this module."""
    payload = {
        "marker_pattern": MARKER_PATTERN,
        "sources": SOURCES,
        "cases": CASES,
        "span_cases": SPAN_CASES,
        "repair_runs": REPAIR_RUNS,
        "extra_repair_runs": EXTRA_REPAIR_RUNS,
        "calibration": {
            kind: calibration_examples(kind)
            for kind in CALIBRATION_SETS
        },
        "evidence": [EVIDENCE_PLACEHOLDERS, EVIDENCE_NOT_PLACEHOLDERS],
        "sweeps": {
            "characters": SWEEP_CHARACTERS,
            "words": SWEEP_WORDS,
            "abbreviations": SWEEP_ABBREVIATIONS,
            "clause_openers": SWEEP_CLAUSE_OPENERS,
            "templates": SWEEP_TEMPLATES,
        },
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def family_counts() -> dict[str, int]:
    counts: dict[str, int] = {}
    for case in (*CASES, *SPAN_CASES):
        counts[case["family"]] = counts.get(case["family"], 0) + 1
    return dict(sorted(counts.items()))
