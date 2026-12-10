/** Extract complete SHA256 values from pasted prose, reports, URLs, or hash lists. */
export function extractSha256(text) {
    const hashes = [];
    const seen = new Set();
    let duplicates = 0;
    // Hex boundaries prevent silently truncating longer hashes or accepting partial ones.
    for (const match of String(text).matchAll(/(?:^|[^a-f0-9])([a-f0-9]{64})(?![a-f0-9])/gi)) {
        const hash = match[1].toLowerCase();
        if (seen.has(hash)) duplicates++;
        else {
            seen.add(hash);
            hashes.push(hash);
        }
    }
    return { hashes, duplicates };
}
