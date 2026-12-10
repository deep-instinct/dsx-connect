from tinydb import TinyDB, Query
import json

from sample_collector_app.database.scan_results_base_db import ScanResultsBaseDB
from sample_collector_app.repository.models.search import SearchModel
from sample_collector_app.repository.view import View
from sample_collector_app.workers.models.scan_results import ScanResultModel


class SearchResultsTinyDB:
    def __init__(self, db_path: str):
        self.db = TinyDB(db_path)
        self.collection = self.db.table('search_results')
        self.next_id = 1 if not self.collection else max(item['search_id'] for item in self.collection.all()) + 1

    def insert(self, search_model: SearchModel, view: View) -> None:
        json_results = view.to_json()
        parent_json = {
            'search_id': self.next_id,
            'search_model': json.loads(search_model.json()),
            'search_result': json_results
        }
        self.collection.insert(parent_json)
        self.next_id += 1

    def delete(self, search_id: int) -> bool:
        scan = Query()
        result = self.collection.remove(scan.search_id == search_id)
        return bool(result)

    def read_all(self) -> list:
        return self.collection.all()

    def find(self, key: str, value: str) -> list[ScanResultModel] | None:
        scan = Query()
        results = self.collection.search(getattr(scan, key) == value)
        return [ScanResultModel(**result) for result in results]


if __name__ == "__main__":
    service = SearchResultsTinyDB('dbx.json')

    # Insert sample records
    service.insert(ScanResultModel(dpa_proxy_scan_id='1'))
    service.insert(ScanResultModel(dpa_proxy_scan_id='2'))
    service.insert(ScanResultModel(dpa_proxy_scan_id='3'))

    # Read all records
    print("All records:")
    print(service.read_all())
    dpa_verdicts = [record.dpa_verdict for record in service.read_all()]
    print(dpa_verdicts)
    # Find records matching a key-value pair
    print("\nRecords matching 'key=example_key':")
    matching_records = service.find("dpa_proxy_scan_id", "1")
    print(matching_records)
