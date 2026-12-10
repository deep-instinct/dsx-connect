// Run with: node --test tests/test_hash_import.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { extractSha256 } from '../sample_collector_app/webapps/static/js/hash_import.mjs';

const first = '46e1dbba4a2fecc48c5f9208b7af92fb37f5fa2f15a81a82c10b2ea79c838c09';
const second = '697ee40f82162ad7564b783b448d5a5dfcc15831de33cddd259a06b87486e37e';

test('extracts SHA256s from annotated reports and deduplicates without case sensitivity', () => {
    const report = `${first} -- emr.exe, empd.exe (Emperador ransomware)\n\n` +
        `${second} -- sdp1.exe\n${first.toUpperCase()}`;
    assert.deepEqual(extractSha256(report), {hashes: [first, second], duplicates: 1});
});

test('accepts punctuation, URLs, and adjacent delimited hashes', () => {
    assert.deepEqual(extractSha256(`${first},${second}`), {hashes: [first, second], duplicates: 0});
    assert.deepEqual(extractSha256(`https://example/files/${first} "${second}"`),
        {hashes: [first, second], duplicates: 0});
});

test('does not truncate longer hex strings or accept incomplete hashes', () => {
    assert.deepEqual(extractSha256(`f${first} ${first}f ${first.slice(1)} ${'a'.repeat(128)}`),
        {hashes: [], duplicates: 0});
    assert.deepEqual(extractSha256('emr.exe <script>alert(1)</script>'), {hashes: [], duplicates: 0});
});
