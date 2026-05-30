from __future__ import annotations

from html.parser import HTMLParser

import markdown as markdown_lib


class _TextHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in {"p", "div", "br", "tr", "li"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if text:
            self.parts.append(text)
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"p", "div", "tr", "li"}:
            self.parts.append("\n")


def html_to_markdown(html: str) -> str:
    parser = _TextHTMLParser()
    parser.feed(html)
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line).strip()


def markdown_to_html(markdown: str) -> str:
    if not markdown.strip():
        return ""
    return markdown_lib.markdown(
        markdown,
        extensions=["extra", "sane_lists", "nl2br"],
        output_format="html5",
    )
