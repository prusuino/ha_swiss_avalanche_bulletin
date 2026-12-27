# Security Policy

## Supported Versions

Only the latest release is supported. Please update to the latest version before reporting an issue.

## Reporting a Vulnerability

This integration only reads publicly published, unauthenticated data from its official Swiss data source, over HTTPS only, from two hosts: `aws.slf.ch` (avalanche bulletin and warning-region lookup) and `measurement-api.slf.ch` (IMIS station and study plot lists, measurements and daily snow data). The data it sends is limited to the latitude/longitude you configure for a bulletin location — by default your Home Assistant home location — which goes to the warning-region lookup on `aws.slf.ch` so that the SLF can resolve the region, plus the codes of the IMIS stations and study plots you selected and the current date, which travel in the request URLs. Nothing else leaves your system; for the IMIS station and study plot lists, your home location is only used locally to sort them by distance. It does not handle credentials, personal data, or write access to any external system. For its bundled cards the integration answers `GET /api/slf_avalanche/bulletin` inside your Home Assistant: the map regions of the current bulletin and the report of each of your bulletin locations, including the coordinates you configured for them. That endpoint requires a logged-in Home Assistant user, like the rest of the Home Assistant API, and only accepts a language code as input. If you still believe you have found a security issue (e.g. in how data is parsed or how entities are exposed), please report it privately via [GitHub Security Advisories](../../security/advisories/new) rather than opening a public issue.

For anything that is not security-sensitive (bugs, feature requests), please use the regular [Issues](../../issues) tab instead.

A voice assistant with a language model can use this integration, from Home Assistant 2026.10 on. What is asked, and the answer, then go to the model the user has chosen, which may run in a cloud. The name of a place that is set up is passed on only where one of its sensors is exposed to the assistant.
