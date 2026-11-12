"""Minimal HTTP client for configuring Jira Data Center.

Bootstrap needs two kinds of calls: the REST API, and a few admin forms
that have no REST equivalent in Data Center (statuses, workflow import,
attaching a workflow scheme). Both go through one session so the setup
wizard, REST and form posts share cookies.

Standard library only, so bootstrap runs in a plain python image.
"""

import html
import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request


class JiraError(Exception):
    pass


class Response:
    def __init__(self, status, url, body):
        self.status = status
        self.url = url
        self.body = body

    def json(self):
        return json.loads(self.body)

    def hidden_inputs(self):
        """Hidden form fields on an HTML page, such as the atl_token."""
        fields = {}
        for match in re.finditer(r"<input\b([^>]*)>", self.body, re.S):
            attrs = match.group(1)
            if 'type="hidden"' not in attrs:
                continue
            name = re.search(r'name="([^"]+)"', attrs)
            value = re.search(r'value="([^"]*)"', attrs)
            if name:
                fields[name.group(1)] = html.unescape(value.group(1)) if value else ""
        return fields

    def input_names(self):
        return set(re.findall(r'<(?:input|select|textarea)\b[^>]*name="([^"]+)"', self.body))


class JiraHttp:
    def __init__(self, base_url, token=None, timeout=300):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))

    def request(self, method, path, json_body=None, form=None, ok=(200, 201, 204)):
        headers = {"X-Atlassian-Token": "no-check", "Accept": "application/json, text/html;q=0.9, */*;q=0.8"}
        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode()
            headers["Content-Type"] = "application/json"
        elif form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                result = Response(resp.status, resp.geturl(), resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as err:
            result = Response(err.code, err.geturl(), err.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, ConnectionError, TimeoutError) as err:
            if ok is None:
                return Response(0, path, str(err))
            raise JiraError(f"{method} {path}: {err}") from err
        if ok is not None and result.status not in ok:
            raise JiraError(f"{method} {path} returned {result.status}: {result.body[:300]}")
        return result

    def get(self, path, ok=(200,)):
        return self.request("GET", path, ok=ok)

    def post_json(self, path, body, ok=(200, 201, 204)):
        return self.request("POST", path, json_body=body, ok=ok)

    def put_json(self, path, body, ok=(200, 201, 204)):
        return self.request("PUT", path, json_body=body, ok=ok)

    def submit_form(self, page, action, fields):
        """Load a form page for its hidden fields, then post it with `fields` added."""
        hidden = self.get(page).hidden_inputs()
        hidden.update(fields)
        return self.request("POST", action, form=hidden, ok=(200,))

    def login(self, username, password):
        """Start a session. Needs the demo's legacy-auth JVM flag on Jira 11."""
        self.post_json("/rest/auth/1/session", {"username": username, "password": password}, ok=(200,))
