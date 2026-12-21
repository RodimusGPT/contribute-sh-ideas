# Seed: A command that checks TOML and prints it as JSON

Size: medium.

## What is the system?

A command-line program that reads a TOML document and prints it as JSON. A document that is not valid TOML is refused with the line and the reason, and a non-zero exit code. The first release follows TOML 1.0.

## Who will use it the day it works?

People who check configuration files in CI, and people who need TOML read in a setting that has no parser to hand.

Demand for this has not been checked. Hearts on the idea, and two people willing to try the release, are the check.

## How can a machine check it?

[toml-test](https://github.com/toml-lang/toml-test) describes itself as a language-agnostic test suite to verify the correctness of TOML parsers and writers. A parser under test reads TOML on standard input. For valid TOML it writes a tagged JSON form to standard output and exits with zero, and for invalid TOML it exits with a non-zero code. The suite covers TOML 1.0 and 1.1.

## Readiness, as a starting point

**First release includes:** the decoder for TOML 1.0, passing the valid and the invalid tests for that version.

**First release leaves out:** what differs in TOML 1.1, the encoder that turns JSON back into TOML, and formatting.

**Example a machine can run:**

    input:    a = 1
    command:  toml-to-json < in.toml
    expected: {"a": {"type": "integer", "value": "1"}}

**Trial users:** to be named. A seed needs two, like any other idea.
