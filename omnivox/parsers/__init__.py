"""One module per Omnivox page. Each parse_* function takes HTML and returns
plain dicts, or raises ParseError if the page doesn't look like expected."""


class ParseError(Exception):
    pass
