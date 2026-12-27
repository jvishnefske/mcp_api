import logging

import datetime
import urllib.request
import urllib.response
import urllib.error
import urllib.parse
from errno import ENETUNREACH

import json
import base64
import ssl


class McpApiClient:
    """Master Control Program API client for the MCP at https://<server>."""

    session_cookie = None

    def __init__(self, server):
        self.auth_endpoint = "https://" + server + "/api/login"
        self.api_endpoint = "https://" + server + "/api"

    def authenticate_with_contact_credentials(self, username, password):
        """perform authentication by contact credentials and store result for execute_request method

        email -- MCP login email
        password -- MCP password
        """
        data = {
            "email": username,
            "password": password,
        }
        encoded_data = urllib.parse.urlencode(data).encode()
        ssl._create_default_https_context = ssl._create_unverified_context
        request = urllib.request.Request(self.auth_endpoint, encoded_data, method="POST")
        request.add_header("ContentType", "application/x-www-form-urlencoded")

        # print(request.__dict__)
        try:
            response = urllib.request.urlopen(request)
            print("AUTH RESPONSE:")
            print(response)
            self.session_cookie = response.headers.get('Set-Cookie')
            # print(response.headers)
            # print(self.session_cookie)
            # print(response.code)

        except urllib.error.URLError:
            print("URLError")

        except OSError as e:
            if e.errno == ENETUNREACH:
                print("Network is unreachable")
            else:
                raise e


    @staticmethod
    def _parse_response(http_response):
        response = http_response.read().decode()
        decoded = json.loads(response)
        if isinstance(decoded, dict) and len(decoded.keys()) == 1:
            return decoded[list(decoded.keys())[0]]
        else:
            return decoded

    def execute_request(self, api_url, api_request_object=None, method=None):
        """
        perform api request and return result as an instance of ApiObject or list of ApiObjects

        api_url -- absolute or relative api resource url
        api_request_object -- any json serializable object to send to API
        method -- HTTP method of api request. Default: GET if api_request_object is None else POST
        """
        if not api_url.startswith("http"):
            api_url = self.api_endpoint + api_url

        if method is None:
            if api_request_object is None:
                method = "GET"
            else:
                method = "POST"

        request = urllib.request.Request(api_url, method=method)
        if api_request_object is not None:
            request.data = json.dumps(api_request_object).encode()

        if self.session_cookie is not None:
            request.add_header('Cookie', self.session_cookie)
        ssl._create_default_https_context = ssl._create_unverified_context

        try:
            response = urllib.request.urlopen(request)
            return McpApiClient._parse_response(response)
        except urllib.error.HTTPError as httpErr:
            if httpErr.code == 400:
                raise Exception(httpErr.read())
            else:
                raise

    def _make_api_request(self, request_string, api_request_object=None, method=None):
        try:    
            return self.execute_request(request_string, api_request_object, method)
        except urllib.error.HTTPError as e:
            print('The server couldn\'t fulfill the request.')
            print('Error code: ', e.code)
        except urllib.error.URLError as e:
            print('We failed to reach a server.')
            print('Reason: ', e.reason)
        return False

    def get_users(self):
        return self.execute_request(self.api_endpoint + "/users?q")

    def get_groups(self):
        return self.execute_request(self.api_endpoint + "/groups")

    def get_user_groups(self, user_id):
        return self.execute_request(self.api_endpoint + "/users/%s/groups" % user_id)

    def get_user_by_nfc(self, nfc_id):
        return next((user for user in self.get_users() if user['nfcID'] == nfc_id), None)

    def get_user_by_email(self, email):
        return next((user for user in self.get_users() if user['email'] == email), None)

    def is_user_in_group(self, user_id, group_id):
        """True when the user is enrolled in the group with this ID."""
        user_groups = self.get_user_groups(user_id)
        group_name = ''
        for group in self.get_groups():
            if group['groupID'] == group_id:
                group_name = group['name']

        enrolled = [group["name"] for group in user_groups if group["enrolled"]]
        return bool(group_name) and group_name in enrolled

    def check_authorization(self, nfc_id, group_id):
        """True when the NFC tag belongs to a user enrolled in the group."""
        user = self.get_user_by_nfc(nfc_id)
        return bool(user) and self.is_user_in_group(user['userID'], group_id)
