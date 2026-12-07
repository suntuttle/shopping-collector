# API 연동 근거 및 검증 상태

확인일: 2026-11-20. 실제 계정 호출 검증은 인증정보 입력 후 수행해야 한다.

| 채널 | 공식 근거 | 반영 내용 |
|---|---|---|
| 네이버 | https://apicenter.commerce.naver.com/llms/llms.txt | bcrypt 전자서명·OAuth, 변경 주문 커서 페이지, 상세 300건, 발주 확인, 발송 EPOST |
| 네이버 | https://apicenter.commerce.naver.com/docs/commerce-api/current/seller-dispatch-product-orders-pay-order-seller | 행별 발송 성공·실패 응답 확인 |
| ESM | https://etapi.gmarket.com/pages/API-가이드 | 마스터 ID, 판매자 ID, HS256 JWT, 허용 IP |
| ESM | https://etapi.gmarket.com/67 | 주문 조회 상태·결제일 기준·페이지, 5초 호출 간격 |
| ESM | https://etapi.gmarket.com/68 | 주문 확인 |
| ESM | https://etapi.gmarket.com/70 | 송장 전송·결과코드 확인 |
| ESM | https://etapi.gmarket.com/142 | deliveryCompanies[].deliveryCompCode/name 중 우체국택배 선택 |
| 카카오 | https://shopping-developers.kakao.com/hc/ko/articles/4578909656975 | ADMIN 키, 판매자 REST 키, channel-ids=101 |
| 카카오 | https://shopping-developers.kakao.com/hc/ko/articles/13068111363215 | 변경 주문 v2, 24시간 제한, 복합 커서 |
| 카카오 | https://shopping-developers.kakao.com/hc/ko/articles/4578918827151 | 주문 상세 |
| 카카오 | https://shopping-developers.kakao.com/hc/ko/articles/4578918853647 | orderIds 배열로 주문 확인 |
| 카카오 | https://shopping-developers.kakao.com/hc/ko/articles/4578935244559 | 송장 비동기 처리, 등록 후 3초 이상 기다려 조회 |
| 쿠팡 | https://developers.coupang.com/ko/api/shipments/po-list-query-by-minute?market=KR | 시간 구간·상태별 주문 조회 |
| 쿠팡 | https://developers.coupang.com/ko/api/shipments/single-po-query-using-shipmentboxid?market=KR | 묶음배송번호 단건 조회 |
| 쿠팡 | https://developers.coupang.com/ko/api/shipments/changing-the-status-to-product-in-preparation?market=KR | PATCH acknowledgement·수령지 재조회 |
| 쿠팡 | https://developers.coupang.com/ko/api/shipments/uploading-waybills?market=KR | 그룹 내 vendorItemId 전체를 전송, 부분 성공 검사 |
| 쿠팡 | https://developers.coupang.com/ko/api/logistics/courier-code?market=KR | EPOST 13자리 |
| 11번가 | https://openapi.11st.co.kr/openapi/OpenApiServiceIntroduce.tmall?introduceType=ORDER | 주문 API 공식 포털, 상세 가이드는 로그인 필요 |

11번가 구현의 주문 endpoint·요청 파라미터는 공개 배포된 `@10xtf/11st-seller-mcp`가 보관한 API 설명의 apiSeq 1876/1635/1634/1888/1725와 대조했다. 이 자료는 공식 로그인 상세 문서의 직접 검증을 대체하지 못한다. 실제 XML 주문 필드·상태값과 결과 코드 대조가 필요하다. 알 수 없는 상태는 출고 불가로 처리한다. 공식 포털 로그인 뒤 categoryNo 110~115의 해당 항목 확인이 필요하다.

독립 상품·추가구성·분리배송 등 특수 주문은 실제 검증 없이 추측하여 자동 발송하지 않는다.

## v2 CS 수집

- 네이버 상품문의: https://apicenter.commerce.naver.com/docs/commerce-api/current/get-comments-contents
- 네이버 주문문의: https://apicenter.commerce.naver.com/docs/commerce-api/current/get-customer-inquiry-pay-user
- 네이버 현재/완료 클레임: https://apicenter.commerce.naver.com/docs/commerce-api/current/seller-get-product-orders-pay-order-seller
- 쿠팡 상품문의: https://developers.coupang.com/ko/api/cs/customer-inquiry-query-by-product?market=KR
- 쿠팡 고객센터 문의: https://developers.coupang.com/ko/api/cs/query-of-coupang-contact-center-inquiries?market=KR
- 쿠팡 반품: https://developers.coupang.com/ko/api/returns/return-cancellation-request-list-query?market=KR
- 쿠팡 교환: https://developers.coupang.com/ko/api/exchanges/query-a-list-of-exchange-requests?market=KR
- 쿠팡 반품 철회: https://developers.coupang.com/ko/api/returns/query-return-return-withdrawal-history-by-date-range?market=KR

쿠팡 새 포털의 family 경로는 변경될 수 있으므로 API 인덱스 https://developers.coupang.com/ko/api 에서 제목으로 확인한다. 11번가 조회 경로는 apiSeq 1626(상품 Q&A), 1796(긴급알리미), 1643(반품 신청), 1648(교환 신청)의 공개 명세와 대조했다. 실계정의 빈 응답은 상품 Q&A `500 / 검색된 대상이 없습니다.`, 교환·반품 `-1 / 해당 건이 없습니다.`, 긴급알리미 `0 / 조회된 결과가 없습니다.`였다. 동일 코드의 다른 오류 메시지는 빈 목록으로 처리하지 않는다. 비어 있지 않은 11번가 CS 필드는 실계정 사례가 생기면 추가 검증이 필요하다.
