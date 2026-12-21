// frontend/vitest.config.js
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { svelteTesting } from '@testing-library/svelte/vite';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

// Node 25+ has its own localStorage global, which stops Vitest installing jsdom's, so the workers turn it off.
// Node without that global needs no flag; Node 22-24 only knows the experimental flag name.
const webstorageOff = !('localStorage' in globalThis)
	? []
	: process.allowedNodeEnvironmentFlags.has('--webstorage')
		? ['--no-webstorage']
		: ['--no-experimental-webstorage'];

export default defineConfig({
	plugins: [svelte(), svelteTesting()],
	// The test config uses the plain svelte plugin (not sveltekit), so `$lib` isn't
	// registered — alias it so components importing `$lib/*` can be unit-tested.
	resolve: {
		alias: { $lib: fileURLToPath(new URL('./src/lib', import.meta.url)) }
	},
	test: {
		environment: 'jsdom',
		setupFiles: ['./vitest-setup.js'],
		globals: true,
		// Forks: each test file runs in a child process, which takes the flag as a Node option.
		pool: 'forks',
		poolOptions: { forks: { execArgv: webstorageOff } }
	}
});
