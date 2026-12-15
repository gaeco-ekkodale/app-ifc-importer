#!/bin/sh
# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

# Replace environment variables in all JavaScript files
# This allows runtime configuration of the built application

# Abort on any failed command and on unset variables: a half-substituted
# bundle still starts, and would talk to a placeholder URL instead of failing.
set -eu

echo "Validating required environment variables..."

# Extract required variables from ENV_KEYS in env.d.ts
REQUIRED_VARS=$(sed -n '/^export const ENV_KEYS = \[/,/^>;/p' /app/env.d.ts | grep -oE 'VITE_[A-Z_]+' || true)

# The key list is the only thing driving the substitution below. If it comes
# back empty the schema format changed, and every placeholder would silently
# stay in the bundle.
if [ -z "$REQUIRED_VARS" ]; then
    echo "ERROR: Could not read ENV_KEYS from /app/env.d.ts."
    exit 1
fi

# Check if all required variables are set
MISSING_VARS=""
for var in $REQUIRED_VARS; do
    # ${var:-} rather than ${var}: under set -u an unset variable would abort
    # here, before we could report all missing ones at once.
    eval "value=\${$var:-}"
    if [ -z "$value" ]; then
        MISSING_VARS="$MISSING_VARS $var"
    fi
done

if [ -n "$MISSING_VARS" ]; then
    echo "ERROR: Required environment variables are not set:$MISSING_VARS"
    echo "Please set these variables in your docker-compose.yml or environment."
    exit 1
fi

echo "All required environment variables are set."
echo "Injecting runtime environment variables..."

# Listed once up front: the bundle is the same for every variable. Vite emits
# hashed file names without whitespace, so word splitting below is safe.
JS_FILES=$(find /usr/share/nginx/html -type f -name "*.js")

newline='
'

# Loop over the known keys in the main shell rather than piping `env` into a
# while loop: the loop body would run in a subshell, so an exit there would
# not stop the script, and values containing '=' or newlines would be mangled.
for name in $REQUIRED_VARS; do
    placeholder="${name}_PLACEHOLDER"
    eval "value=\${$name:-}"

    # The placeholder sits inside a double-quoted JS string (vite.config.ts
    # defines it via JSON.stringify), so these characters would break out of
    # the string or change its meaning. Reject rather than try to escape them.
    case "$value" in
        *\"* | *\\* | *"$newline"*)
            echo "ERROR: ${name} must not contain a double quote, a backslash or a newline."
            exit 1
            ;;
    esac

    echo "Replacing ${placeholder} with value from ${name}"

    # Escape what is special in a sed replacement: the backslash, '&' (the
    # matched text) and '|', the delimiter used below.
    escaped_value=$(printf '%s\n' "$value" | sed 's/[\\&|]/\\&/g')

    for file in $JS_FILES; do
        sed -i "s|${placeholder}|${escaped_value}|g" "$file"
    done
done

echo "Environment variables injected successfully"

# Execute the CMD
exec "$@"
