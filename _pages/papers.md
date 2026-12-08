---
layout: page
permalink: /papers/
title: papers
description:
nav: true
nav_order: 2
highlight_author: Tafreshi
---

<!--
  _pages/papers.md
  Rendered from _data/scholar_papers.yml, which .github/workflows/update-scholar.yml
  refreshes weekly from Google Scholar (bin/update_scholar.py).
  To hide a Scholar entry, add its ID to _data/scholar_exclude.yml.
-->

{% assign scholar = site.data.scholar_papers %}

<div class="publications">
  <p>
    <a href="{{ scholar.profile_url }}">Google Scholar</a> &middot; {{ scholar.citations }} citations &middot; h-index {{ scholar.h_index }}
  </p>

{% assign years = scholar.papers | group_by: 'year' | sort: 'name' | reverse %}
{% for year in years %}

<h2 class="bibliography">{% if year.name %}{{ year.name }}{% else %}undated{% endif %}</h2>
<ol class="bibliography">
  {% for paper in year.items %}
    <li>
      <div id="{{ paper.id }}">
        <div class="title">{{ paper.title }}</div>
        <div class="author">
          {% assign authors = paper.authors | split: ', ' %}
          {% for author in authors %}
            {%- if author contains page.highlight_author -%}
              <em>{{ author }}</em>
            {%- else -%}
              {{ author }}
            {%- endif -%}
            {%- unless forloop.last %}, {% endunless -%}
          {% endfor %}
        </div>
        <div class="periodical">
          {% if paper.journal %}
            <em>{{ paper.journal }}</em>
            {%- if paper.volume %} {{ paper.volume }}{% if paper.issue %}({{ paper.issue }}){% endif %}{% endif -%}
            {%- if paper.pages %}: {{ paper.pages }}{% endif -%}
            {%- if paper.year %}, {{ paper.year }}{% endif %}
          {% else %}
            <em>{{ paper.venue }}</em>
          {% endif %}
        </div>
        <div class="links">
          {% if paper.url %}
            <a href="{{ paper.url }}" class="btn btn-sm z-depth-0" role="button">{% if paper.doi %}DOI{% else %}Paper{% endif %}</a>
          {% endif %}
          <a
            href="https://scholar.google.com/citations?view_op=view_citation&hl=en&user={{ scholar.user }}&citation_for_view={{ scholar.user }}:{{ paper.id }}"
            class="btn btn-sm z-depth-0"
            role="button"
            >Cited by {{ paper.citations }}</a
          >
        </div>
      </div>
    </li>
  {% endfor %}
</ol>
{% endfor %}

  <p class="text-muted mt-4">
    <small>Updated automatically from Google Scholar{% if scholar.updated %}; last change {{ scholar.updated | date: '%B %-d, %Y' }}{% endif %}.</small>
  </p>
</div>
