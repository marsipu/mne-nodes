
{% for section in sections.values() %}
{% for category in definitions if category in section %}
### {{ definitions[category]["name"] }}

{% for text, issues in section[category].items() %}
* {{ text.rstrip(".") }}
  ({{ issues | join(",\n  ") }}).
{% endfor %}

{% endfor %}
{% endfor %}
