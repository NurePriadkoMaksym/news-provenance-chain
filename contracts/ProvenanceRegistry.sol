// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {IProvenanceRegistry} from "./interfaces/IProvenanceRegistry.sol";

/// @title Provenance registry of news articles
/// @notice Publishers register articles by their content hash. The registry keeps the article lifecycle
///         as a finite state machine and the reputation of publishers.
/// @dev Only hashes and digests are stored. Text, title, source URL and publisher name stay off-chain
///      or in events, so no personal data is kept in contract storage.
contract ProvenanceRegistry is AccessControl, Pausable, IProvenanceRegistry {
    /// @notice Role of the VerificationMarket: changes publisher reputation.
    bytes32 public constant MARKET_ROLE = keccak256("MARKET_ROLE");
    /// @notice Role of CredibilityOracle and VerificationMarket: moves articles between statuses.
    bytes32 public constant STATUS_ROLE = keccak256("STATUS_ROLE");

    /// @notice Maximum number of records returned by one page of getArticles.
    uint256 public constant MAX_PAGE = 50;
    /// @notice Maximum length of a publisher name in bytes.
    uint256 public constant MAX_NAME_LENGTH = 64;

    /// @notice Publisher record packed into two storage slots.
    struct Publisher {
        uint64 registeredAt;
        int64 reputation;
        uint32 articles;
        bool registered;
        bytes32 metadataDigest;
    }

    mapping(address => Publisher) private _publishers;
    Article[] private _articles;
    /// @dev contentHash => articleId + 1 (0 means "not registered")
    mapping(bytes32 => uint256) private _idPlusOne;

    event PublisherRegistered(address indexed publisher, string name, string metadataURI, bytes32 metadataDigest);
    event ArticleRegistered(
        uint256 indexed articleId,
        address indexed publisher,
        bytes32 contentHash,
        bytes32 cidDigest,
        string contentCID,
        string sourceUrl
    );
    event ReputationUpdated(address indexed publisher, int64 delta, int64 newScore);
    event ArticleStatusChanged(uint256 indexed articleId, ArticleStatus from, ArticleStatus to);

    error PublisherNotRegistered(address caller);
    error PublisherAlreadyRegistered(address caller);
    error ArticleAlreadyExists(bytes32 contentHash);
    error ArticleNotFound(uint256 articleId);
    error InvalidHash();
    error InvalidName();
    error EmptyCID();
    error InvalidTransition(uint256 articleId, ArticleStatus from, ArticleStatus to);

    /// @param admin Receives DEFAULT_ADMIN_ROLE (in production: a multisig wallet).
    constructor(address admin) {
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
    }

    /// @notice Registers the caller as a publisher. The name and metadata link are published in the event only.
    /// @param name Public name of the outlet, 1..64 bytes.
    /// @param metadataURI Link to the off-chain profile (IPFS), its keccak256 digest is stored.
    function registerPublisher(string calldata name, string calldata metadataURI) external {
        uint256 length = bytes(name).length;
        if (length == 0 || length > MAX_NAME_LENGTH) revert InvalidName();
        Publisher storage publisher = _publishers[msg.sender];
        if (publisher.registered) revert PublisherAlreadyRegistered(msg.sender);
        bytes32 digest = keccak256(bytes(metadataURI));
        publisher.registered = true;
        publisher.registeredAt = uint64(block.timestamp);
        publisher.metadataDigest = digest;
        emit PublisherRegistered(msg.sender, name, metadataURI, digest);
    }

    /// @notice Registers an article. The full CID and source URL go to the event, storage keeps digests.
    /// @param contentHash keccak256 of the normalized article text.
    /// @param contentCID IPFS CID of the article text.
    /// @param sourceUrl Original URL of the article (event only).
    /// @return articleId Identifier of the new article.
    function registerArticle(bytes32 contentHash, string calldata contentCID, string calldata sourceUrl)
        external
        whenNotPaused
        returns (uint256 articleId)
    {
        Publisher storage publisher = _publishers[msg.sender];
        if (!publisher.registered) revert PublisherNotRegistered(msg.sender);
        if (contentHash == bytes32(0)) revert InvalidHash();
        if (bytes(contentCID).length == 0) revert EmptyCID();
        if (_idPlusOne[contentHash] != 0) revert ArticleAlreadyExists(contentHash);

        articleId = _articles.length;
        bytes32 cidDigest = keccak256(bytes(contentCID));
        _articles.push(
            Article({
                contentHash: contentHash,
                publisher: msg.sender,
                publishedAt: uint64(block.timestamp),
                status: ArticleStatus.Registered,
                cidDigest: cidDigest
            })
        );
        _idPlusOne[contentHash] = articleId + 1;
        unchecked {
            ++publisher.articles;
        }
        emit ArticleRegistered(articleId, msg.sender, contentHash, cidDigest, contentCID, sourceUrl);
        emit ArticleStatusChanged(articleId, ArticleStatus.None, ArticleStatus.Registered);
    }

    /// @notice Free check of provenance by content hash, for readers.
    /// @return exists True if the hash is registered.
    /// @return publisher Address of the publisher.
    /// @return publishedAt Block time of the registration.
    /// @return articleId Identifier of the article (0 if it does not exist).
    function verifyProvenance(bytes32 contentHash)
        external
        view
        returns (bool exists, address publisher, uint64 publishedAt, uint256 articleId)
    {
        uint256 idPlusOne = _idPlusOne[contentHash];
        if (idPlusOne == 0) return (false, address(0), 0, 0);
        Article storage article = _articles[idPlusOne - 1];
        return (true, article.publisher, article.publishedAt, idPlusOne - 1);
    }

    /// @notice Moves an article to a new status. Only transitions of the state machine are allowed:
    ///         Registered->Scored, Scored->UnderReview, UnderReview->ConfirmedCredible|ConfirmedFake|Unverified,
    ///         Unverified->UnderReview. Everything else reverts with InvalidTransition.
    /// @param articleId Article identifier.
    /// @param status New status.
    function setStatus(uint256 articleId, ArticleStatus status) external onlyRole(STATUS_ROLE) {
        Article storage article = _get(articleId);
        ArticleStatus from = article.status;
        if (!isTransitionAllowed(from, status)) revert InvalidTransition(articleId, from, status);
        article.status = status;
        emit ArticleStatusChanged(articleId, from, status);
    }

    /// @notice Changes publisher reputation after a finished verification round.
    /// @param publisher Publisher address.
    /// @param delta Positive or negative change.
    function updateReputation(address publisher, int64 delta) external onlyRole(MARKET_ROLE) {
        Publisher storage record = _publishers[publisher];
        if (!record.registered) revert PublisherNotRegistered(publisher);
        int64 score = record.reputation + delta;
        record.reputation = score;
        emit ReputationUpdated(publisher, delta, score);
    }

    /// @notice Emergency stop: new articles are not accepted.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _pause();
    }

    /// @notice Lifts the emergency stop.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) {
        _unpause();
    }

    /// @notice Transition table of the article state machine.
    function isTransitionAllowed(ArticleStatus from, ArticleStatus to) public pure returns (bool) {
        if (from == ArticleStatus.Registered) return to == ArticleStatus.Scored;
        if (from == ArticleStatus.Scored) return to == ArticleStatus.UnderReview;
        if (from == ArticleStatus.UnderReview) {
            return to == ArticleStatus.ConfirmedCredible || to == ArticleStatus.ConfirmedFake
                || to == ArticleStatus.Unverified;
        }
        if (from == ArticleStatus.Unverified) return to == ArticleStatus.UnderReview;
        return false;
    }

    /// @inheritdoc IProvenanceRegistry
    function getArticle(uint256 articleId) external view returns (Article memory) {
        return _get(articleId);
    }

    /// @inheritdoc IProvenanceRegistry
    function articleExists(uint256 articleId) external view returns (bool) {
        return articleId < _articles.length;
    }

    /// @notice Returns a publisher record.
    function getPublisher(address publisher) external view returns (Publisher memory) {
        return _publishers[publisher];
    }

    /// @notice Number of registered articles.
    function articleCount() external view returns (uint256) {
        return _articles.length;
    }

    /// @notice Returns articles page by page.
    /// @param offset Index of the first article.
    /// @param limit Maximum number of articles, capped at MAX_PAGE.
    function getArticles(uint256 offset, uint256 limit) external view returns (Article[] memory page) {
        uint256 total = _articles.length;
        if (offset >= total) return new Article[](0);
        if (limit > MAX_PAGE) limit = MAX_PAGE;
        uint256 end = offset + limit > total ? total : offset + limit;
        page = new Article[](end - offset);
        for (uint256 i = offset; i < end; ++i) {
            page[i - offset] = _articles[i];
        }
    }

    function _get(uint256 articleId) internal view returns (Article storage) {
        if (articleId >= _articles.length) revert ArticleNotFound(articleId);
        return _articles[articleId];
    }
}
