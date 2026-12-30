"""Resume an interrupted backfill from the next missing batch of a published document."""

import getpass
import sys
from contextlib import closing

from ai.shared.retrieval import infer
from tests.support import member


def rebuild(client, document):
    url = f"documents/{document}/vectors"
    batch = client.post(url, json={}).raise_for_status().json()
    while batch:
        embeddings = infer([x["text"] for x in batch])
        updates = [
            dict(attempt=x["attempt"], chunkId=x["chunkId"], embedding=v)
            for x, v in zip(batch, embeddings, strict=True)
        ]
        batch = client.post(url, json={"updates": updates}).raise_for_status().json()
        yield len(updates)


if __name__ == "__main__":
    user, document = sys.argv[1:]
    with closing(member({user: getpass.getpass()}, user)) as client:
        print("Rebuilt", sum(rebuild(client, document)))
