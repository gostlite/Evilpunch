import re
import asyncio
import logging
import json
from playwright.async_api import async_playwright
from urllib.parse import urlparse, parse_qs

# --- Microsoft Office 365 Specific Configuration ---
PUPPET_CONFIGS = [
    {
        'name': 'Microsoft Office 365',
        'host': 'https://login.microsoftonline.com',
        'extract_path': '/common/login',
        'request_match': r'^/common/SAS/ProcessAuth.*$',
        'response_trigger': '/landingv2',
        'username_selector': '#i0116',
        'password_selector': '#i0118',
        'next_button_selector': '#idSIButton9',
        'submit_button_selector': '#idSIButton9',
        'stay_signed_in_selector': '#idBtn_Back',
        'mfa_selector': '.displaySign',  # MFA prompt
        'auth_code_param': 'code'
    }
]

logger = logging.getLogger(__name__)
_puppet_cookie_cache = {}
_puppet_auth_codes = {}

async def _handle_microsoft_auth_flow(config, page, credentials=None):
    """
    Handle the complete Microsoft O365 authentication flow including MFA.
    """
    try:
        # Wait for login page to load
        await page.wait_for_selector(config['username_selector'], timeout=10000)
        
        # Enter username if provided
        if credentials and 'username' in credentials:
            await page.fill(config['username_selector'], credentials['username'])
            await page.click(config['next_button_selector'])
            await page.wait_for_timeout(2000)
        
        # Enter password if provided  
        if credentials and 'password' in credentials:
            await page.wait_for_selector(config['password_selector'], timeout=10000)
            await page.fill(config['password_selector'], credentials['password'])
            await page.click(config['submit_button_selector'])
            await page.wait_for_timeout(3000)
        
        # Handle "Stay signed in?" prompt
        try:
            stay_signed = await page.query_selector(config['stay_signed_in_selector'])
            if stay_signed:
                await stay_signed.click()
                await page.wait_for_timeout(2000)
        except:
            pass  # Prompt might not appear
        
        # Check for MFA prompt
        try:
            mfa_element = await page.query_selector(config['mfa_selector'])
            if mfa_element:
                logger.info(f"[PUPPET] MFA prompt detected for {config['name']}")
                # Here you could integrate with MFA bypass methods
                # For now, we'll just wait for manual completion
                await page.wait_for_timeout(10000)  # Wait for manual MFA
        except:
            pass  # No MFA
        
        # Wait for redirect to complete
        await page.wait_for_timeout(5000)
        
        # Extract all cookies
        cookies = await page.context.cookies()
        
        # Extract auth code from URL if present
        current_url = page.url
        parsed = urlparse(current_url)
        query_params = parse_qs(parsed.query)
        
        if config['auth_code_param'] in query_params:
            auth_code = query_params[config['auth_code_param']][0]
            _puppet_auth_codes[current_url] = auth_code
            logger.info(f"[PUPPET] Extracted auth code: {auth_code[:20]}...")
        
        return cookies
        
    except Exception as e:
        logger.error(f"[PUPPET] Error in auth flow: {e}")
        return []

async def _run_puppet_automation(config, credentials=None):
    """
    Run Playwright automation for Microsoft authentication.
    """
    async with async_playwright() as p:
        logger.info(f"[PUPPET] [{config['name']}] Launching browser...")
        
        browser = await p.chromium.launch(
            headless=False,  # Set to True for production
            args=[
                '--disable-blink-features=AutomationControlled',
                '--no-sandbox',
                '--disable-setuid-sandbox',
                '--disable-dev-shm-usage',
                '--disable-gpu',
                '--window-size=1280,720'
            ]
        )
        
        context = await browser.new_context(
            viewport={'width': 1280, 'height': 720},
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            locale='en-US',
            timezone_id='America/New_York'
        )
        
        try:
            page = await context.new_page()
            
            # Navigate to Microsoft login
            extract_url = f"{config['host'].rstrip('/')}{config['extract_path']}"
            logger.info(f"[PUPPET] [{config['name']}] Navigating to {extract_url}")
            
            response = await page.goto(extract_url, wait_until='networkidle', timeout=30000)
            logger.info(f"[PUPPET] Navigation status: {response.status if response else 'No response'}")
            
            # Handle the authentication flow
            cookies = await _handle_microsoft_auth_flow(config, page, credentials)
            
            if cookies:
                logger.info(f"[PUPPET] [{config['name']}] Extracted {len(cookies)} cookies")
                
                # Store session cookies for later use
                session_cookies = [c for c in cookies if 'session' in c['name'].lower() or 
                                  'token' in c['name'].lower() or 
                                  'auth' in c['name'].lower()]
                
                cache_key = f"{config['name']}_{config['host']}"
                _puppet_cookie_cache[cache_key] = session_cookies
                
                # Also store in file for persistence
                with open('microsoft_cookies.json', 'w') as f:
                    cookie_data = [{'name': c['name'], 'value': c['value'], 
                                   'domain': c['domain'], 'path': c['path']} 
                                  for c in session_cookies]
                    json.dump(cookie_data, f)
            
            await browser.close()
            return cookies
            
        except Exception as e:
            logger.error(f"[PUPPET] [{config['name']}] Error: {e}")
            await browser.close()
            return []

async def puppet_onrequest(request):
    """
    Intercept the specific Microsoft GET request you mentioned.
    This handles: /common/SAS/ProcessAuth
    """
    try:
        url_path = str(request.rel_url.path)
        url_full = str(request.url)
        
        for config in PUPPET_CONFIGS:
            if re.match(config['request_match'], url_path):
                logger.info("🫆" * 40)
                logger.info(f"[PUPPET] Intercepting Microsoft auth request: {url_path}")
                logger.info(f"[PUPPET] Full URL: {url_full}")
                
                # Extract credentials from intercepted POST data if available
                credentials = {}
                if hasattr(request, 'post_data'):
                    post_data = request.post_data
                    if 'login' in post_data:
                        credentials['username'] = post_data['login']
                    if 'passwd' in post_data:
                        credentials['password'] = post_data['passwd']
                
                # Run puppet automation to get fresh cookies
                cookies = await _run_puppet_automation(config, credentials)
                
                if cookies:
                    # Format cookies for the request
                    cookie_header = '; '.join([f"{c['name']}={c['value']}" for c in cookies])
                    
                    # Store in request for later use
                    request.headers['Cookie'] = cookie_header
                    request['puppet_cookies'] = cookies
                    request['puppet_processed'] = True
                    
                    logger.info(f"[PUPPET] Added {len(cookies)} cookies to request")
                    logger.info(f"[PUPPET] Cookie header: {cookie_header[:100]}...")
                
                # Modify the request to bypass normal processing
                request['bypass_proxy'] = True
                
                logger.info("🫆" * 40)
                break
                
        return request
        
    except Exception as e:
        logger.error(f"[PUPPET] Error in puppet_onrequest: {e}", exc_info=True)
        return request

async def puppet_onresponse(response):
    """
    Handle responses and inject cookies when trigger is hit.
    """
    try:
        url_path = str(response.url.path) if hasattr(response.url, 'path') else str(response.url)
        url_full = str(response.url)
        
        for config in PUPPET_CONFIGS:
            if config['response_trigger'] in url_path:
                logger.info("🫆" * 40)
                logger.info(f"[PUPPET RESPONSE] Trigger hit: {url_path}")
                
                # Get cookies from cache
                cache_key = f"{config['name']}_{config['host']}"
                cookies = _puppet_cookie_cache.get(cache_key, [])
                
                if cookies:
                    # Prepare cookies for injection
                    puppet_set_cookies = []
                    for cookie in cookies:
                        cookie_data = {
                            'name': cookie.get('name', ''),
                            'value': cookie.get('value', ''),
                            'domain': cookie.get('domain', config['host'].replace('https://', '')),
                            'path': cookie.get('path', '/'),
                            'maxAge': cookie.get('expires', 3600) if 'expires' in cookie else 3600,
                            'httpOnly': cookie.get('httpOnly', True),
                            'secure': cookie.get('secure', True),
                            'sameSite': cookie.get('sameSite', 'None')
                        }
                        puppet_set_cookies.append(cookie_data)
                    
                    # Attach to response
                    response.puppet_set_cookies = puppet_set_cookies
                    
                    logger.info(f"[PUPPET RESPONSE] Attached {len(puppet_set_cookies)} cookies")
                    
                    # Also store in global cache for this URL
                    _puppet_cookie_cache[url_full] = puppet_set_cookies
                
                logger.info("🫆" * 40)
                break
                
        return response
        
    except Exception as e:
        logger.error(f"[PUPPET RESPONSE] Error: {e}")
        return response

def get_puppet_cookies(url_path=None, response=None):
    """
    Get puppet cookies for injection.
    """
    # Try to get from response first
    if response and hasattr(response, 'puppet_set_cookies'):
        return response.puppet_set_cookies
    
    # Try global cache
    if url_path:
        # First try exact match
        if url_path in _puppet_cookie_cache:
            return _puppet_cookie_cache[url_path]
        
        # Then try partial match
        for key, cookies in _puppet_cookie_cache.items():
            if url_path in key:
                return cookies
    
    # Try Microsoft-specific cache
    for config in PUPPET_CONFIGS:
        cache_key = f"{config['name']}_{config['host']}"
        if cache_key in _puppet_cookie_cache:
            return _puppet_cookie_cache[cache_key]
    
    return None

def inject_puppet_cookies(stream_response, url_path=None, resp=None):
    """
    Inject puppet cookies into the stream response.
    """
    puppet_cookies = get_puppet_cookies(url_path, resp)
    
    if not puppet_cookies:
        return 0
    
    cookies_injected = 0
    for cookie_data in puppet_cookies:
        try:
            stream_response.set_cookie(
                name=cookie_data['name'],
                value=cookie_data['value'],
                domain=cookie_data.get('domain', ''),
                path=cookie_data.get('path', '/'),
                max_age=cookie_data.get('maxAge', 3600),
                httponly=cookie_data.get('httpOnly', True),
                secure=cookie_data.get('secure', True),
                samesite=cookie_data.get('sameSite', 'None')
            )
            cookies_injected += 1
            logger.info(f"[PUPPET] ✅ Injected cookie: {cookie_data['name']}")
        except Exception as e:
            logger.error(f"[PUPPET] ❌ Error injecting cookie {cookie_data['name']}: {e}")
    
    return cookies_injected

def puppet_onerror(error):
    logger.error(f"[PUPPET ERROR] {error}")

def puppet_oncomplete(complete):
    logger.info(f"[PUPPET COMPLETE] {complete}")

def puppet_onclose(close):
    logger.info("[PUPPET] Browser session closed")