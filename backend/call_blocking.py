"""Inbound caller blocking. Pure dialplan actions; numbers are strictly validated."""
import re

NUMBER=re.compile(r"\+?[0-9]{7,15}")
NANP=re.compile(r"(?:\+?1)?([2-9][0-9]{2}[2-9][0-9]{6})")
MAX_BLOCKED=200


def caller_forms(number):
    """Exact caller ID spellings to reject for one saved number."""
    if not isinstance(number,str) or not NUMBER.fullmatch(number):
        raise ValueError("invalid blocked caller number")
    match=NANP.fullmatch(number)
    if not match:
        return (number,)
    digits=match[1]
    return (digits,"1"+digits,"+1"+digits)


def screened(actions,blocked):
    """Wrap one inbound route so listed callers are refused before anything rings."""
    if len(blocked)>MAX_BLOCKED:
        raise ValueError("too many blocked callers")
    forms=sorted({form for number in blocked for form in caller_forms(number)})
    if not forms:
        return list(actions)
    # FILTER keeps caller-supplied text out of the dialplan expression.
    checks=["Set(PBX_CALLER=${FILTER(0-9+,${CALLERID(num)})})"]
    checks+=[f'GotoIf($["${{PBX_CALLER}}"="{form}"]?blocked)' for form in forms]
    return [*checks,*actions,"(blocked)Hangup(21)"]
