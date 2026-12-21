# Seed: A command that says which saved examples a JSON Schema change breaks

Size: medium. It is the one seed here that starts from a job to be done, not from a standard.

## What is the system?

A command-line program that compares two versions of a JSON Schema against a folder of saved example documents. It lists the examples whose result changes, as newly rejected or newly accepted, and it works offline. It reuses an existing validator. A schema that is itself malformed is reported as its own kind of error, apart from an example that fails.

## Who will use it the day it works?

A maintainer who is about to change a schema that other people's data depends on, such as an API's request format or a configuration file's schema. Today they learn what broke after the change ships.

Demand for this has not been checked. Hearts on the idea, and two people willing to try the release, are the check.

## How can a machine check it?

A set of fixtures written by the team: pairs of schemas, a folder of examples, and the expected report for each. The validator underneath is checked against the validation suite of the [JSON Schema Test Suite](https://github.com/json-schema-org/JSON-Schema-Test-Suite). That suite [has no way to assert that a schema is invalid](https://github.com/json-schema-org/JSON-Schema-Test-Suite/issues/825), so the malformed-schema cases are fixtures too.

## Readiness, as a starting point

**First release includes:** one version of JSON Schema, schemas and examples read from local files, a report as text and as JSON, and three exit codes: nothing changed, something changed, and a malformed schema.

**First release leaves out:** references to remote schemas, other versions of JSON Schema, and advice on how to fix what broke.

**Example a machine can run:**

    input:    old.json holds {"properties": {"age": {"type": "integer"}}}, new.json adds "minimum": 0 to age, and examples/a.json holds {"age": -1}
    command:  schema-change-check old.json new.json examples/
    expected: one line, newly rejected: examples/a.json, and exit code 1

**Trial users:** to be named. A seed needs two, like any other idea.
