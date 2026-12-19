"""GitHub Projects (v2, GraphQL): list projects, fields, items with field values, add items, set
field values (status, iteration-free fields), archive items."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError
from gh_insights_mcp.tools._common import Registrar, clamp, gh

_OWNER_KIND = """query($login:String!){repositoryOwner(login:$login){__typename}}"""
_FIELDS = """fields(first:50){nodes{
  ... on ProjectV2FieldCommon{id name dataType}
  ... on ProjectV2SingleSelectField{options{id name}}
  ... on ProjectV2IterationField{configuration{iterations{id title startDate}}}}}"""


async def _owner_field(ctx: Context, owner: str) -> str:
    gh(ctx).owner(owner)
    data = await gh(ctx).graphql(_OWNER_KIND, {"login": owner})
    kind = (data.get("repositoryOwner") or {}).get("__typename")
    if kind not in ("User", "Organization"):
        raise GitHubError(f"No user or organization {owner!r}.")
    return "organization" if kind == "Organization" else "user"


async def _project(ctx: Context, owner: str, number: int) -> dict:
    field = await _owner_field(ctx, owner)
    data = await gh(ctx).graphql(
        f"query($o:String!,$n:Int!){{{field}(login:$o){{projectV2(number:$n){{id title url "
        f"shortDescription closed {_FIELDS}}}}}}}", {"o": owner, "n": int(number)})
    p = (data.get(field) or {}).get("projectV2")
    if not p:
        raise GitHubError(f"Project {number} not found for {owner}.")
    return p


_FN = "field{... on ProjectV2FieldCommon{name}}"
_ITEMS_Q = ("""query($o:String!,$n:Int!,$first:Int!){OWNER(login:$o){projectV2(number:$n){
  items(first:$first){totalCount nodes{id type isArchived
    content{... on Issue{number title state url repository{nameWithOwner}}
             ... on PullRequest{number title state url repository{nameWithOwner}}
             ... on DraftIssue{title}}
    fieldValues(first:20){nodes{
      ... on ProjectV2ItemFieldTextValue{text FN}
      ... on ProjectV2ItemFieldNumberValue{number FN}
      ... on ProjectV2ItemFieldDateValue{date FN}
      ... on ProjectV2ItemFieldSingleSelectValue{name FN}
      ... on ProjectV2ItemFieldIterationValue{title FN}
    }}}}}}}""").replace("FN", _FN)


def _field_value(v: dict) -> tuple[str | None, Any]:
    name = ((v.get("field") or {}).get("name"))
    for key in ("text", "number", "date", "name", "title"):
        if key in v and v[key] is not None:
            return name, v[key]
    return name, None


def register(t: Registrar) -> None:
    @t.read
    async def list_projects(ctx: Context, owner: str, limit: int = 20,
                            include_closed: bool = False) -> list[dict]:
        """Projects (v2) of a user or organization."""
        field = await _owner_field(ctx, owner)
        data = await gh(ctx).graphql(
            f"query($o:String!,$first:Int!){{{field}(login:$o){{projectsV2(first:$first,"
            f"orderBy:{{field:UPDATED_AT,direction:DESC}}){{nodes{{number title url closed "
            f"updatedAt items{{totalCount}}}}}}}}}}", {"o": owner, "first": clamp(limit)})
        nodes = ((data.get(field) or {}).get("projectsV2") or {}).get("nodes") or []
        return [{"number": p["number"], "title": p["title"], "closed": p["closed"],
                 "items": p["items"]["totalCount"], "updated_at": p["updatedAt"],
                 "html_url": p["url"]} for p in nodes if include_closed or not p["closed"]]

    @t.read
    async def get_project(ctx: Context, owner: str, number: int) -> dict:
        """A project with its fields (and the options of single-select fields like Status)."""
        p = await _project(ctx, owner, number)
        fields = []
        for f in (p.get("fields") or {}).get("nodes") or []:
            row = {"name": f.get("name"), "type": f.get("dataType")}
            if f.get("options"):
                row["options"] = [o["name"] for o in f["options"]]
            if f.get("configuration"):
                row["iterations"] = [i["title"] for i in f["configuration"]["iterations"]]
            fields.append(row)
        return {"id": p["id"], "title": p["title"], "description": p.get("shortDescription"),
                "closed": p.get("closed"), "html_url": p.get("url"), "fields": fields}

    @t.read
    async def list_project_items(ctx: Context, owner: str, number: int, limit: int = 50
                                 ) -> dict:
        """Items (issues, PRs, draft notes) on a project with all their field values (Status,
        Priority, Iteration, ...)."""
        field = await _owner_field(ctx, owner)
        data = await gh(ctx).graphql(_ITEMS_Q.replace("OWNER", field),
                                     {"o": owner, "n": int(number), "first": clamp(limit)})
        items = (((data.get(field) or {}).get("projectV2") or {}).get("items") or {})
        out = []
        for it in items.get("nodes") or []:
            content = it.get("content") or {}
            values = dict(_field_value(v) for v in (it.get("fieldValues") or {}).get("nodes") or []
                          if v)
            values.pop(None, None)
            values.pop("Title", None)
            out.append({"item_id": it["id"], "type": it.get("type"),
                        "title": content.get("title"), "number": content.get("number"),
                        "state": content.get("state"),
                        "repo": (content.get("repository") or {}).get("nameWithOwner"),
                        "archived": it.get("isArchived"), "fields": values})
        return {"total": items.get("totalCount"), "items": out}

    @t.write
    async def add_project_item(ctx: Context, owner: str, number: int, repo: str = "",
                               issue_number: int = 0, draft_title: str = "",
                               draft_body: str = "") -> dict:
        """Add an issue or PR (`repo` + `issue_number`) to a project, or create a draft item
        (`draft_title`). Returns the new item id for update_project_item_field."""
        c = gh(ctx)
        p = await _project(ctx, owner, number)
        if draft_title:
            data = await c.graphql(
                """mutation($p:ID!,$t:String!,$b:String){addProjectV2DraftIssue(input:{
                projectId:$p,title:$t,body:$b}){projectItem{id}}}""",
                {"p": p["id"], "t": draft_title, "b": draft_body or None}, mutation=True)
            return {"item_id": data["addProjectV2DraftIssue"]["projectItem"]["id"]}
        if not (repo and issue_number):
            raise GitHubError("Pass repo + issue_number, or draft_title.")
        node = (await c.get_json(f"{c.repo(repo)}/issues/{int(issue_number)}"))["node_id"]
        data = await c.graphql(
            """mutation($p:ID!,$c:ID!){addProjectV2ItemById(input:{projectId:$p,contentId:$c})
            {item{id}}}""", {"p": p["id"], "c": node}, mutation=True)
        return {"item_id": data["addProjectV2ItemById"]["item"]["id"]}

    @t.write
    async def update_project_item_field(ctx: Context, owner: str, number: int, item_id: str,
                                        field: str, value: str) -> str:
        """Set a field on a project item by field NAME, e.g. field='Status', value='In
        progress'. Works for single-select (option name), iteration (title), text, number and
        date (YYYY-MM-DD) fields. value='' clears the field."""
        c = gh(ctx)
        p = await _project(ctx, owner, number)
        fields = (p.get("fields") or {}).get("nodes") or []
        f = next((x for x in fields if (x.get("name") or "").lower() == field.lower()), None)
        if not f:
            raise GitHubError(f"No field {field!r}; have: "
                              f"{', '.join(x.get('name', '?') for x in fields)}")
        base_vars = {"p": p["id"], "i": item_id, "f": f["id"]}
        if value == "":
            await c.graphql("""mutation($p:ID!,$i:ID!,$f:ID!){clearProjectV2ItemFieldValue(
                input:{projectId:$p,itemId:$i,fieldId:$f}){clientMutationId}}""",
                            base_vars, mutation=True)
            return f"Cleared {f['name']}"
        dtype = f.get("dataType")
        if dtype == "SINGLE_SELECT":
            opt = next((o for o in f.get("options") or [] if o["name"].lower() == value.lower()),
                       None)
            if not opt:
                raise GitHubError(f"No option {value!r} for {f['name']}; have: "
                                  f"{', '.join(o['name'] for o in f.get('options') or [])}")
            val: dict = {"singleSelectOptionId": opt["id"]}
        elif dtype == "ITERATION":
            its = (f.get("configuration") or {}).get("iterations") or []
            it = next((i for i in its if i["title"].lower() == value.lower()), None)
            if not it:
                raise GitHubError(f"No iteration {value!r}; have: "
                                  f"{', '.join(i['title'] for i in its)}")
            val = {"iterationId": it["id"]}
        elif dtype == "NUMBER":
            try:
                val = {"number": float(value)}
            except ValueError as e:
                raise GitHubError(f"{f['name']} needs a number.") from e
        elif dtype == "DATE":
            val = {"date": value}
        elif dtype == "TEXT":
            val = {"text": value}
        else:
            raise GitHubError(f"Field type {dtype} can't be set with this tool.")
        await c.graphql("""mutation($p:ID!,$i:ID!,$f:ID!,$v:ProjectV2FieldValue!){
            updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f,value:$v})
            {projectV2Item{id}}}""", {**base_vars, "v": val}, mutation=True)
        return f"Set {f['name']} = {value}"

    @t.destructive
    async def archive_project_item(ctx: Context, owner: str, number: int, item_id: str,
                                   unarchive: bool = False) -> str:
        """Archive (hide) or unarchive a project item."""
        p = await _project(ctx, owner, number)
        name = "unarchiveProjectV2Item" if unarchive else "archiveProjectV2Item"
        await gh(ctx).graphql(
            f"mutation($p:ID!,$i:ID!){{{name}(input:{{projectId:$p,itemId:$i}})"
            f"{{clientMutationId}}}}", {"p": p["id"], "i": item_id}, mutation=True)
        return "Unarchived" if unarchive else "Archived"
