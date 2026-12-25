from typing import Annotated
from urllib.parse import parse_qsl
from uuid import UUID

from pydantic import AfterValidator, BaseModel, StringConstraints

from miramedia.core.schemas import ResponseModel

# The parameters that the web lists write into the address: filters, search, sort,
# and group. A page number is not a part of a view.
_PARAMETERS = {"f", "q", "s", "g"}


def _list_parameters(value: str) -> str:
    names = [name for name, _ in parse_qsl(value, keep_blank_values=True)]
    if len(names) != len(set(names)) or not set(names) <= _PARAMETERS:
        msg = "The view can have only one each of f, q, s, and g"
        raise ValueError(msg)
    return value


ListName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z-]{0,39}$")]
ViewName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
ViewQuery = Annotated[
    str, StringConstraints(max_length=4000), AfterValidator(_list_parameters)
]


class SavedViewRead(ResponseModel):
    id: UUID
    name: str
    query: str


class SavedViewCreate(BaseModel):
    list_name: ListName
    name: ViewName
    query: ViewQuery
    # Give the view with this name the new content.
    replace: bool = False


class SavedViewRename(BaseModel):
    name: ViewName
