# Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
#
# This file is part of the gaeco platform system.
#
# Use of this file is governed by the terms of the license
# in LICENSE.md at the root of this repository.
# Unauthorized copying, modification, distribution, or use of this file,
# via any medium, is strictly prohibited except as expressly permitted
# under that license.

import sys
import os

# Add Server/ to sys.path so that `src.*` imports work for tests.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
