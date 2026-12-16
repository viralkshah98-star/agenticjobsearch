"""Offline tests for LinkedIn job-alert parsing and matching."""

from email.message import EmailMessage

import httpx

from agenticjobsearch import linkedin
from agenticjobsearch.sources import Company

# Same layout as LinkedIn's real digest emails (Dec 2026), with made-up roles.
PLAIN = """Hi Alex,
Wiz is hiring for a Senior Solutions Engineer role. This is based on your alert for “Senior Solutions Engineer…”.
Senior Solutions Engineer
Wiz
New York, NY
Top applicant
View job: https://www.linkedin.com/comm/jobs/view/4011111111/?trackingId=abc%3D%3D&refId=x

---------------------------------------------------------

Forward Deployed Engineer
Tiny Startup
United States
Top applicant
Apply with resume & profile
View job: https://www.linkedin.com/comm/jobs/view/4022222222/?trackingId=def

---------------------------------------------------------
See all jobs: https://www.linkedin.com/comm/jobs/search?x=1
"""

HTML = """<html><body><table>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4033333333/?refId=x">GRC Manager</a></td></tr>
<tr><td><p>Vanta · Remote (US)</p></td></tr>
</table></body></html>"""


def test_parse_plain_text_alert():
    alerts = linkedin.parse_alerts(PLAIN)
    assert [(a.title, a.company, a.location) for a in alerts] == [
        ("Senior Solutions Engineer", "Wiz", "New York, NY"),
        ("Forward Deployed Engineer", "Tiny Startup", "United States")]
    assert alerts[0].url == "https://www.linkedin.com/jobs/view/4011111111/"  # tracking removed


def test_parse_html_alert():
    msg = EmailMessage()
    msg.set_content("no links here")
    msg.add_alternative(HTML, subtype="html")
    alerts = linkedin.parse_alerts(*linkedin.message_text(msg))
    assert len(alerts) == 1 and alerts[0].company == "Vanta" and alerts[0].title == "GRC Manager"
    assert alerts[0].location == "Remote (US)"


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url.startswith("https://boards-api.greenhouse.io/v1/boards/wiz/jobs"):
        return httpx.Response(200, json={"jobs": [
            {"title": "Senior Solutions Engineer, Cloud Security", "absolute_url": "https://gh/wiz/1",
             "location": {"name": "New York, NY"}, "content": "Security role. We sponsor visas."}]})
    return httpx.Response(404)


def test_resolve_uses_company_posting_when_found():
    alerts = linkedin.parse_alerts(PLAIN)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    jobs = linkedin.resolve(alerts, [Company("Wiz", "greenhouse", "wiz")], client)
    assert jobs[0].url == "https://gh/wiz/1" and "sponsor" in jobs[0].description
    # Not on a supported job board: kept with the LinkedIn link and no description.
    assert jobs[1].url.startswith("https://www.linkedin.com/jobs/view/") and jobs[1].description == ""
    assert jobs[1].remote  # "United States" counts as US-wide
