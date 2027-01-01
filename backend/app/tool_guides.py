"""How the chat has to read a result of ``poe2_tool.py``, printed with that result as ``how_to_answer``.

A rule about a field only matters once that field is there. In the system prompt it cost every message
its length and was lost among the others; here it comes with the result it is about. The system prompt
keeps what is needed before a call: which tool, when, and its arguments.
"""
from __future__ import annotations

from typing import Any

# (key that must have a value somewhere in the result, or "" for always; rule)
_Rules = tuple[tuple[str, str], ...]

_SKILL_TRIAL: _Rules = (
    ("", "Put side by side: `instead_of` (the old skill now), `with_the_replaced_skills_supports` (the new one with the supports the user already has) and `with_best_supports` (its `parts` are the numbers with those supports in). Compare `damage_per_use_x_speed` with the same field, not only `dps`. Name `effect_on_main_skill` when it is not 0, and `missing_attributes`."),
    ("", "Then say what the numbers leave out: the condition in `description` (Magnetic Salvo needs lingering arrows of other Lightning Attacks) and that `damage_per_use_x_speed` counts ONE hit per use: when `projectiles` is above 1, say how many hits on one enemy would make it better than the old skill instead of giving a flat no."),
    ("no_damage", "`no_damage`: the skill deals none itself or does not fit the weapon. Judge it by `as_a_buff`, `effect_on_main_skill` and its text."),
)

_TRADE: _Rules = (
    ("url", "Give the `url` as a Markdown link, exactly as printed, ONE link per search you ran. To change a search, run the tool again: never edit a link or build one yourself."),
    ("url", "Describe the filters in plain PoE terms (\"60+ total Life\"), never stat IDs (`pseudo.…`, `explicit.stat_…`) or words like \"fuzzy match\"."),
    ("warnings", "Pass each of the `warnings` on to the user in one line."),
    ("stat_candidates", "Run the tool once more with `--stat` set to the exact `text` of the candidate the user meant, its `#` replaced by the wanted number and its `type` as prefix when it is not explicit (`--stat \"implicit:+30 to maximum Life\"`, `--stat \"rune:+12% to Fire Resistance\"`); ask the user only if two candidates are equally plausible."),
    ("unresolved", "The filters in `unresolved` are NOT in the search. Never present a link as complete while its `unresolved` is non-empty: say which filter was left out."),
)

_RULES: dict[str, _Rules] = {
    "support-gems": (
        ("skills", "Recommend from `swaps`: name the skill, what comes out, what goes in, the DPS before and after and the change in mana cost and area. `skills` starts with the main skill and the highest damage: keep that order, a small gain there is usually worth more than a large one on a side skill. When `swaps` is empty, say the current supports are already the best measured ones and to keep them."),
        ("if_a_support_socket_is_free", "`if_a_support_socket_is_free` is only for an empty socket: never present those percentages as the gain of a swap."),
        ("only_under_a_condition", "Mention `only_under_a_condition` at most briefly, with its condition."),
        ("utility", "Never advise removing a `utility` support for damage without saying what is lost."),
        ("condition_off", "A current support with `condition_off` waits for a condition that is off in PoB2's Config: its `dps_percent` is too low, `dps_percent_if_met` is what it gives while the condition holds. Never call it weak or its removal free: name the condition and both numbers, and say it is only worth replacing if the user never meets that condition. Do not claim that the skill meets it, and do not promise the option is visible in PoB2."),
        ("not_calculated", "`not_calculated` on a current support lists effects PoB2 cannot calculate, so its `dps_percent` leaves them out. When a swap takes out such a support, name the effect that is lost and that it is not in the numbers."),
        ("nothing_calculated", "With `nothing_calculated` the worth of a support is unknown: say so, never call it weak or advise replacing it because of its number."),
        ("not_measured", "For a skill in `not_measured`, choose with `gems --for-skill`, estimate from the exact effects and recommend one, marked as your estimate."),
    ),
    "try-skill": _SKILL_TRIAL,
    "spirit-skills": (
        ("", "Recommend from `raise_damage` and `raise_defences`, with the numbers. `while_active` counts only while what is in `with` holds: always name that condition, and for a skill that gives charges lead with `with_one_charge` and give `while_active` as the ceiling. `average_over_a_fight` is the calculated gain where it is given: use that number, not a guess of your own, and compare the skill with the others by it. Name `needs` and `missing_attributes`."),
        ("how_the_conditions_work", "`how_the_conditions_work` explains each condition and names the skills of the build that touch it: check there that one of them really does it, and often enough; if the best one fails that, recommend the next one that works."),
        ("", "The tool switches the conditions and charges on itself, so never ask the user to set PoB2's Config. Only skills in `not_calculated` have no number: say so for those alone."),
    ),
    "try-item": (
        ("results", "Answer from `results`: `verdict`, DPS and EHP before and after, then what `changes` lose. For two rings or two weapons there is a row for each slot: name the better one."),
        ("attributes_short", "With `attributes_short`, the item is only worth wearing once the missing attribute comes from somewhere else: put that in the first sentence and say how (an attribute node of the passive tree gives +5, a rune, a mod on another item)."),
        ("not_calculated", "`not_calculated` is the part you estimate yourself."),
    ),
    "runes": (
        ("for_damage", "`for_damage` and `for_survival` are the best runes for each item; each replaces `take_out` (\"None\" is an empty socket). `cheaper_tiers` has the same gain in percent for the lower tiers: name an affordable one next to a Perfect rune. `best_damage_set` is for items with several sockets."),
        ("", "Give the DPS and EHP change and what is lost (`changes`). A replaced rune is destroyed: say so, and advise keeping the current one when the gain is small. When you suggest changes in several items, or for a resistance, check them together with one `--try` run before you state the result."),
        ("conditional", "Say the condition of a `conditional` rune."),
    ),
    "instil": (
        ("for_damage", "Recommend one notable, two at most: name, what it does, its three `emotions` in order, DPS and EHP change and what is lost (`changes`). `for_damage_with_common_emotions` is the affordable choice: name it next to one that needs Concentrated or Potent emotions."),
        ("", "Everything is compared with the notable that is on the amulet now (`now.instilled`), which is replaced. When the gain is small, advise keeping it."),
        ("conditional", "Say the condition of a `conditional` notable and whether this build meets it."),
        ("not_calculated", "`not_calculated` lines are not in the number: judge them yourself and say so."),
        ("amulet_note", "Pass on `amulet_note`."),
    ),
    "endgame-tree": (
        ("take_in_this_order", "Give the points in the order of `take_in_this_order`, the wanted ones by name with their effect; sum up those `on_the_way`. For `choose_one` name the option to pick. Say how many `points` it takes."),
        ("notables", "`notables` is everything in the branch: choose what fits the user's goal, then run the tool again with one `--want` per name for the order and the cost. Do not pour out the list."),
        ("out_of_points", "`out_of_points` did not fit in the points: say what to add next."),
        ("not_found", "`not_found` matched nothing: look at the branch without `--want` and use a name from there."),
        ("source", "The source is the game's own files: say that in words. Never link a wiki page you did not open."),
        ("local_name", "`local_name` is the game's own name in the user's language: write it with the English `name` in brackets the first time. Never translate a name yourself: without `local_name` use the English one."),
        ("already_taken", "`already_taken` points are ticked on the app's map: the plan goes on from there, `have_already` needs no point."),
        ("free", "`free` passives cost no point."),
        ("points_available", "`points_available` is what the player has left, from the app's map or `--points`."),
        ("", "Without `points_available` you do not know the player's points: say from which point on the plan is optional, and that the points can be ticked on the map in the app's Passive Tree tab."),
    ),
    "current-guides": (
        ("guides", "These guides are for the current league. Choose the one or two that fit what the player wants, by how their main skill plays: read its text before you praise it. Link them with their `updated` date. Being listed says nothing about strength: do not call one the best or meta because of it."),
        ("guides_by_class", "Titles only: run it again with `--class` for the class you choose, for the links and dates."),
        ("outdated_left_out", "`outdated_left_out` guides are from before this league: do not look for them and do not mention them."),
        ("", "When there is no guide that fits, say so and advise from the skills' own texts. Never fall back on an older guide."),
    ),
    "waystone-search": (
        ("danger", "Give `danger.search` in a code block, exactly as it is, quotes included: it goes into the stash's search box and only waystones WITHOUT those mods stay lit. `caution.search` is the stricter one: it also hides mods that hit a weaker spot of this build, but not those that make a map harder for every build (critical hits, burning ground, less flask charges), because nearly every waystone has one. Never change or shorten a search."),
        ("danger", "Say in a few words which mods it hides (`hides`) and why they hurt this build; `left_out` did not fit. When `danger.search` is empty no mod is that dangerous: say so."),
        ("language", "The search only works in a game client of `language`: say which one, and offer the other when the user plays in another language. Mods are judged by their highest roll."),
    ),
    "trade-link": (
        *_TRADE,
        ("weights", "`link_type: pob2_weighted`: say the link is PoB2-weighted, name the top 3-4 `weights` in plain words, that the user must be logged in on the trade site (it refuses weighted searches otherwise), and that clicking \"Sum\" on the site sorts by it. It is only the SECOND link, after an ordinary one for the mods you recommend."),
        ("weighted_unavailable", "This link is not PoB2-weighted: tell the user why in one line (`weighted_unavailable.message`) and use an ordinary `trade-link` with `--category` and `--stat`."),
    ),
    "trade-price": (
        *_TRADE,
        ("mods_searched", "The first search asked for items at least as good as this one in every mod of `mods_searched`, so what its few cheapest listings ask is the most this item sells for: take the price from them, not from the median. A listing with a further strong mod is better than the item and asks more than it is worth. Name what was compared in one line, and any `mods_left_out`."),
        ("much_better_mods", "Every listing of the first search has a far higher roll of `much_better_mods` than this item, so it is another class of item: never give those prices as the price of this one, only as what the better ones ask. `with_fewer_mods` searched for the roll this item has."),
        ("with_fewer_mods", "`with_fewer_mods` is a second search. For a unique it is any copy: when copies as good as this one ask clearly more, the roll is worth that, so price it by the first search and say which roll it is. For any other item it asked for the best mods only, because hardly any item as good is for sale: those items are WORSE, so find the ones closest to this item by their `mods`, never take the cheapest as its price, give a range, say that it is uncertain, and advise to start high and lower the price."),
        ("mods", "Each listing in `cheapest` comes with its `mods`: read them before you name a price, and go by the listings that are really like the item the user means. When several listings lack one of its good mods and are no better in the others, the item is worth at least what they ask: never name a price below that."),
        ("cheapest_price", "Never convert between currencies with a rate you remember. Only `currency_order` says what one is worth in another: without it, name prices in the currency of the listings only. Check that your price is above what worse items ask and below what better ones ask."),
        ("too_broad", "`reliability.too_broad`: these are the worst of thousands of items. Never give this as the price of an item the user has: run it again with `--similar` and all mods of that item."),
        ("cheapest_price", "`cheapest_price` is the cheapest listing in its own currency; `price` is the median asking price among the ~20 cheapest listings, not a market price. Mention the `disclosure` once per conversation, and pass on the caveats in `summary` whenever `reliability.low_confidence`, `reliability.partial` or `reliability.mixed_currency` is true."),
    ),
}

_PRICE_ERRORS = {
    "price_check_disabled": "The user has not turned the feature on: do NOT call it again and do NOT state or guess a price. Tell the user in their language that the live price check is off, that it uses the trade site's undocumented API, is not approved by Grinding Gear Games and is at the user's own risk, and that they can turn it on themselves with the \"Live price check\" switch in the app's Settings (the choice is saved). Mention only that switch, no configuration file or environment variable, and do NOT offer to turn it on or to change any file or setting yourself. Then run `trade-link` with the same filters so they can look at the prices themselves.",
    "rate_limited": "Tell the user the `message` (\"try again in N seconds/minutes\") and give the `url`; do NOT call it again in this turn.",
    "fuzzy_filters": "A mod was only matched approximately: call it once more with the exact mod text from the `fuzzy` list if one clearly is what the user meant, otherwise ask the user which mod they mean; never give a price for a near match.",
    "unknown_league": "Use one of the `valid_leagues`, or drop `--league`.",
    "no_filters": "Ask what item to price.",
    "unresolved_filters": "Correct the listed filters (English names / mod text) and call it once more. If the retry says the same, do NOT give or guess a price: tell the user, in their language, which filter could not be found, suggest writing the item/mod name in English or pasting the item copied with Ctrl+C in game, and give the `url` as a search without that filter.",
}
_OTHER_PRICE_ERROR = "Relay the `message`, give the `url` if present, and do NOT retry in this turn."


def _has(result: Any, key: str) -> bool:
    """Whether ``key`` has a non-empty value anywhere in ``result``."""
    if isinstance(result, dict):
        return bool(result.get(key)) or any(_has(value, key) for value in result.values())
    return isinstance(result, list) and any(_has(value, key) for value in result)


def how_to_answer(command: str, result: Any) -> list[str]:
    """The rules for reading this result of ``command``; empty when there are none."""
    if not isinstance(result, dict):
        return []
    if command == "support-gems" and _has(result, "with_best_supports"):
        command = "try-skill"  # A skill the build lacks is calculated in a copy instead
    error = result.get("error")
    if error and command == "trade-price":
        return [_PRICE_ERRORS.get(str(error), _OTHER_PRICE_ERROR), *(rule for key, rule in _TRADE if key and _has(result, key))]
    if error and command != "trade-link":
        return []
    return [rule for key, rule in _RULES.get(command, ()) if not key or _has(result, key)]
