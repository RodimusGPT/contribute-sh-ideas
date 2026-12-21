# Seed: A command that renders Mustache templates

Size: small to medium.

## What is the system?

A command-line program that renders a Mustache template with data given as JSON, following the Mustache spec. It reads partials from a folder.

## Who will use it the day it works?

People who generate configuration files, messages, or pages from templates in scripts, and want one small program to do it.

Demand for this has not been checked. Hearts on the idea, and two people willing to try the release, are the check.

## How can a machine check it?

[The Mustache spec](https://github.com/mustache/spec) calls itself the formal standard for Mustache. Its spec files are YAML, with JSON versions beside them, and each holds test cases. Files whose names begin with a tilde describe optional modules. The repository is under the MIT licence.

## Readiness, as a starting point

**First release includes:** every required module of the spec.

**First release leaves out:** the optional modules, which are the files that begin with a tilde.

**Example a machine can run:**

    input:    the template is Hello, {{name}}! and data.json holds {"name": "world"}
    command:  mustache template.mustache data.json
    expected: Hello, world!

**Trial users:** to be named. A seed needs two, like any other idea.
