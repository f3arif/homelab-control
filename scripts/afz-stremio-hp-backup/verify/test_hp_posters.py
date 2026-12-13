import io
import json
import unittest
from unittest.mock import Mock
from gateway import Gateway

HP="https://hpenvy.tailc9bb62.ts.net:8448"
LOCAL="afzlib:"+"d"*24
PUBLIC="https://example.com"
TOKEN="t"*48
PATH="/art/poster/afzlib_"+"d"*24+".jpg?media=movie"


class PosterTest(unittest.TestCase):
    def setUp(self):
        self.g=Gateway(TOKEN,PUBLIC,HP,opener=Mock())

    def test_only_missing_covers(self):
        item={"id":LOCAL,"type":"movie","poster":"https://private.ts.net/secret.jpg"}
        changed=self.g.transform({"metas":[item]})["metas"][0]
        self.assertEqual(changed["poster"],self.g.base+PATH)
        self.assertNotIn("secret",json.dumps(changed))
        self.assertIsNone(self.g.authorize(PATH))
        self.assertEqual(self.g.authorize("/"+TOKEN+PATH),PATH)
        self.g.opener.open.assert_not_called()

    def test_normal_poster(self):
        item={"id":"tt1234567","type":"series","poster":"https://example.com/ok.jpg"}
        self.assertEqual(self.g.transform({"meta":item})["meta"],item)
        item["poster"]=""
        self.assertEqual(self.g.transform({"meta":item})["meta"]["poster"],
                         self.g.base+"/art/poster/tt1234567.jpg?media=series")

    def test_other_types_and_routes(self):
        raw={"metas":[{"type":"movie","id":"tt12345/../admin"},
                      {"type":"series","id":LOCAL},{"id":LOCAL,"type":"sport"}]}
        self.assertEqual(self.g.transform(raw),raw)
        route=PATH+"&url=https://other.invalid"
        self.assertIsNone(self.g.authorize("/"+TOKEN+route))
        self.assertEqual(self.g.hp_poster_route("/art/poster/ok.jpg"),"/art/poster/ok.jpg")
        self.g.opener.open.assert_not_called()

    def test_trust_only_the_id(self):
        doc={"meta":{"type":"movie","id":LOCAL,"imdb_id":"tt1234567",
                     "poster":"https://private.ts.net/ignore"}}
        def reply():
            data=io.BytesIO(json.dumps(doc).encode())
            data.status=200
            return data
        self.g.opener.open.return_value=reply()
        self.assertEqual(self.g.hp_poster_route(PATH),"/art/poster/tt1234567.jpg?media=movie")
        self.assertEqual(self.g.opener.open.call_args.args[0].full_url,HP+"/meta/movie/"+LOCAL+".json")
        for key,value in [("imdb_id","tt1234567/../admin"),("id","mismatch"),("type","tv")]:
            baseline=doc["meta"][key]
            doc["meta"][key]=value
            self.g.opener.open.return_value=reply()
            self.assertIsNone(self.g.hp_poster_route(PATH))
            doc["meta"][key]=baseline

    def test_no_other_routes_or_private_streams(self):
        self.assertEqual(self.g.transform({"streams":[{"url":"https://private.ts.net/film"}]}),
                         {"streams":[]})
        other=Gateway(TOKEN,PUBLIC)
        raw={"meta":{"type":"movie","id":LOCAL}}
        self.assertEqual(other.transform(raw),raw)
