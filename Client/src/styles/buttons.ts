// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import type { Components, Theme } from '@mui/material/styles'
import { NEUTRAL_BORDER, NEUTRAL_HOVER } from './neutrals'

/** The border of a neutral outlined button on hover. */
const NEUTRAL_BORDER_HOVER = '#9AA3B2'

/**
 * One look of the buttons in every module: flat, the text as written, 8 px corners, and the
 * outlined button of the primary or inherited colour neutral, with a light border - as in the
 * toolbars. Buttons of another colour, such as error, keep it.
 */
export const buttonComponents: Components<Omit<Theme, 'components'>> = {
	MuiButton: {
		defaultProps: { disableElevation: true },
		styleOverrides: {
			root: ({ ownerState, theme }) => ({
				textTransform: 'none',
				fontWeight: 600,
				borderRadius: 8,
				...(ownerState.variant === 'outlined' &&
					(ownerState.color === undefined || ownerState.color === 'primary' || ownerState.color === 'inherit') && {
						color: theme.palette.text.primary,
						borderColor: NEUTRAL_BORDER,
						'&:hover': { borderColor: NEUTRAL_BORDER_HOVER, backgroundColor: NEUTRAL_HOVER },
					}),
			}),
		},
	},
}
