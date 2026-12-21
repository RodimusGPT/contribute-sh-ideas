# Seed: A command that applies JSON Patches

Size: small. A good first system for a closed test.

## What is the system?

A command-line program that applies a JSON Patch (RFC 6902) to a JSON document and prints the result. When a patch cannot be applied, it changes nothing, says which operation failed and why, and exits with a non-zero code. It includes JSON Pointer (RFC 6901), which a patch uses for its paths.

## Who will use it the day it works?

People who apply or review patches to configuration files and API resources from scripts and CI.

Demand for this has not been checked. Hearts on the idea, and two people willing to try the release, are the check.

## How can a machine check it?

The public [JSON Patch tests](https://github.com/json-patch/json-patch-tests) hold two files: `tests.json`, and `spec_tests.json` with the cases from the RFC. Each record gives a document, a patch, and either the expected result or the error the patch must raise. The suite is under the Apache License 2.0.

## Readiness, as a starting point

**First release includes:** the six operations (add, remove, replace, move, copy, and test), and an error for every record that expects one.

**First release leaves out:** making a patch from two documents, and JSON Merge Patch.

**Example a machine can run:**

    input:    doc.json holds {"foo": "bar"}, and patch.json holds [{"op": "add", "path": "/baz", "value": "qux"}]
    command:  json-patch doc.json patch.json
    expected: {"baz": "qux", "foo": "bar"}, compared as JSON and not as text

**Trial users:** to be named. A seed needs two, like any other idea.
