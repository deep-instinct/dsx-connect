export class DaysAgoModelImpl {
    constructor(days_ago, modifier) {
        this.days_ago = days_ago;
        this.modifier = modifier;
    }
}
export class FileSizeModelImpl {
    constructor(byte_size, modifier, size) {
        this.byte_size = byte_size;
        this.modifier = modifier;
        this.size = size;
    }
}
export class PositivesModelImpl {
    constructor(positives, modifier) {
        this.positives = positives;
        this.modifier = modifier;
    }
}
export class SearchModelImpl {
    constructor(file_type, first_seen, first_seen_days_ago, positives, search_id, search_limit, size, tags) {
        this.file_type = file_type;
        this.first_seen = first_seen;
        this.first_seen_days_ago = first_seen_days_ago;
        this.positives = positives;
        this.search_id = search_id;
        this.search_limit = search_limit;
        this.size = size;
        this.tags = tags;
    }
}
