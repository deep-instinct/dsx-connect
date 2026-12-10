import pathlib

from sample_collector_app.models.config import read_config, write_config, Config
from abc import ABC, abstractmethod


class ConfigWorker(ABC):
    # TODO convert this to use TinyDb for real persistence and worker sharing
    def __init__(self, config: Config):
        super().__init__()
        self._config = config

    @property
    def config(self) -> Config:
        return self._config

    @config.setter
    def config(self, value: Config):
        self._config = value

    @abstractmethod
    def load_config(self):
        pass

    @abstractmethod
    def save_config(self):
        pass

    def shutdown(self):
        pass


# mostly for testing
class JsonConfigWorker(ConfigWorker):
    def __init__(self, source: dict):
        super().__init__()
        self._source = source
        self._config = self.load_config()

    def load_config(self) -> Config:
        return Config(**self._source)

    def save_config(self):
        """
        Persists any changes to configuration
        """
        pass  # nothing to do here


class FileConfigWorker(ConfigWorker):
    def __init__(self, source: pathlib.Path):
        self._source = source
        conf: Config = self.load_config()
        super().__init__(conf)

    def load_config(self) -> Config:
        return read_config(self._source)

    def save_config(self):
        """
        Persists any changes to configuration
        """
        write_config(self._source, self._config)
