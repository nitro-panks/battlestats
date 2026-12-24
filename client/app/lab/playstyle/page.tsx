import React from 'react';
import type { Metadata } from 'next';
import PlaystyleScatter from './PlaystyleScatter';

// Exploration page, not a product surface: hull and damage-mode axes for every ship type,
// scored from the WG encyclopedia. Data is a local file written by
// scripts/explore/playstyle_axes.py; the page shows an instruction when the
// file is absent.
export const metadata: Metadata = {
    title: 'Battleships Stat Lab',
    robots: { index: false, follow: false },
};

export default function PlaystyleLabPage() {
    return <PlaystyleScatter />;
}
