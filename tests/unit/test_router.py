import pytest
from werkzeug.exceptions import MethodNotAllowed, NotFound

from patera.router import Router


def handler():
    return None


def other():
    return None


def test_match_returns_endpoint_and_params():
    router = Router()
    router.add_route("/users/<int:user_id>", handler, ["GET"], "users.get")
    endpoint, params = router.match("/users/5", "GET")
    assert endpoint is handler
    assert params == {"user_id": 5}


def test_duplicate_endpoint_name_is_rejected():
    router = Router()
    router.add_route("/a", handler, ["GET"], "dup")
    with pytest.raises(ValueError):
        router.add_route("/b", other, ["GET"], "dup")


def test_unknown_path_raises_not_found():
    router = Router()
    router.add_route("/a", handler, ["GET"], "a")
    with pytest.raises(NotFound):
        router.match("/missing", "GET")


@pytest.mark.parametrize("path", ["/items/", "/items"])
def test_method_not_allowed_regardless_of_trailing_slash(path):
    router = Router(strict_slashes=False)
    router.add_route("/items/", handler, ["GET"], "items")
    assert router.match(path, "GET")[0] is handler
    with pytest.raises(MethodNotAllowed) as exc:
        router.match(path, "POST")
    assert "GET" in exc.value.valid_methods


def test_strict_slashes_keeps_not_found_for_other_form():
    router = Router(strict_slashes=True)
    router.add_route("/items/", handler, ["GET"], "items")
    with pytest.raises(NotFound):
        router.match("/items", "POST")


RULES = [
    ("/", ["GET"]),
    ("/items", ["GET"]),
    ("/items/", ["POST"]),
    ("/items/new", ["GET"]),
    ("/items/<int:item_id>", ["GET", "DELETE"]),
    ("/items/<name>", ["GET", "PUT"]),
    ("/items/<int:item_id>/edit", ["GET"]),
    ("/<path:anything>", ["PATCH"]),
    ("/docs/", ["GET"]),
    ("/a//b", ["GET"]),
    ("/a b/č", ["GET"]),
]


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("backwards", [False, True])
def test_paths_without_parameters_match_as_in_werkzeug(strict, backwards):
    router = Router(strict_slashes=strict)
    for number, (rule, methods) in enumerate(RULES[::-1] if backwards else RULES):
        router.add_route(rule, lambda number=number: number, methods, f"r{number}")
    werkzeug = router.copy()
    werkzeug._exact.clear()
    assert router._exact and router.copy()._exact == router._exact

    def outcome(tested: Router, path: str, method: str):
        try:
            endpoint, values = tested.match(path, method)
        except Exception as exc:  # NotFound, MethodNotAllowed, RequestRedirect
            methods = sorted(getattr(exc, "valid_methods", None) or [])
            return type(exc), methods, getattr(exc, "new_url", None)
        return endpoint, dict(values)

    paths = {rule for rule, _ in RULES}
    paths |= {path + "/" for path in paths} | {path.rstrip("/") for path in paths}
    paths |= {"/items/5", "/items/x", "/items//new", "//items", "/a/b", "/no/where"}
    for path in sorted(paths):
        for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            expected = outcome(werkzeug, path, method)
            assert outcome(router, path, method) == expected, (method, path)


def test_exact_matches_do_not_share_their_values():
    router = Router()
    router.add_route("/a", handler, ["GET"], "a")
    first = router.match("/a", "GET")[1]
    first["added"] = 1  # type: ignore[index]
    assert router.match("/a", "GET")[1] == {}
